using System.Collections.Concurrent;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

internal sealed record EngineEvent(string Name, string? RunId, JsonObject Data);

internal sealed class EngineException(string code, string message) : Exception(message)
{
    internal string Code { get; } = code;
}

internal sealed class EngineClient : IAsyncDisposable
{
    private const int MaxRequestBytes = 1024 * 1024;
    private const int MaxPendingRequests = 32;

    private readonly Process process;
    private readonly CancellationTokenSource lifetime = new();
    private readonly SemaphoreSlim writeGate = new(1);
    private readonly SemaphoreSlim requestSlots = new(MaxPendingRequests);
    private readonly ConcurrentDictionary<string, TaskCompletionSource<JsonObject>> pending = new();
    private readonly object shutdownLock = new();
    private readonly Task stdoutReader;
    private readonly Task stderrReader;
    private Task? shutdown;
    private int closing;
    private int broken;

    internal event Action<EngineEvent>? EventReceived;
    internal event Action<string>? Disconnected;

    internal static string DataDirectory { get; } = DefaultDataDirectory();

    private static string DefaultDataDirectory()
    {
        if (OperatingSystem.IsWindows())
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "GetItTaxed");
        string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        if (OperatingSystem.IsMacOS()) return Path.Combine(home, "Library", "Application Support", "GetItTaxed");
        string? xdg = Environment.GetEnvironmentVariable("XDG_DATA_HOME");
        return Path.Combine(!string.IsNullOrWhiteSpace(xdg) && Path.IsPathRooted(xdg) ? xdg : Path.Combine(home, ".local", "share"), "GetItTaxed");
    }

    private static string BundledInterpreter(string directory) => OperatingSystem.IsWindows()
        ? Path.Combine(directory, "python.exe")
        : Path.Combine(directory, "runtime", "bin", "python3.12");

    private EngineClient(Process process)
    {
        this.process = process;
        stdoutReader = ReadStdoutAsync();
        stderrReader = DrainStderrAsync();
    }

    internal static EngineClient Start(string? dataDirectory = null, bool requireBundled = false)
    {
        var (python, engineDirectory) = LocateEngine(requireBundled);
        dataDirectory = dataDirectory is null ? DataDirectory : Path.GetFullPath(dataDirectory);
        Directory.CreateDirectory(dataDirectory);
        var startInfo = new ProcessStartInfo(python)
        {
            WorkingDirectory = engineDirectory,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardInputEncoding = new UTF8Encoding(false),
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
            UseShellExecute = false,
            CreateNoWindow = true,
        };
        foreach (string argument in new[] { "-B", "-X", "utf8", "-u", "-m", "getittaxed", "host", "--data-dir", dataDirectory })
        {
            startInfo.ArgumentList.Add(argument);
        }
        try
        {
            return new EngineClient(Process.Start(startInfo)
                ?? throw new EngineException("engine_start", "The private audit engine could not be started."));
        }
        catch (System.ComponentModel.Win32Exception)
        {
            throw new EngineException("engine_start", "The private audit engine could not be started. Check the installation and reconnect.");
        }
    }

    private static (string Python, string EngineDirectory) LocateEngine(bool requireBundled)
    {
        if (requireBundled)
        {
            string directory = Path.Combine(AppContext.BaseDirectory, "engine");
            string python = BundledInterpreter(directory);
            if (!File.Exists(python) || !File.Exists(Path.Combine(directory, "getittaxed", "__main__.py")))
            {
                throw new EngineException("engine_missing", "The private engine for this installed version is missing.");
            }
            return (python, directory);
        }
        var directories = new List<string>();
        for (var directory = new DirectoryInfo(AppContext.BaseDirectory);
             directory is not null;
             directory = directory.Parent)
        {
            directories.Add(Path.Combine(directory.FullName, "engine"));
        }

        string? developmentPython = Environment.GetEnvironmentVariable("GETITTAXED_PYTHON");
        if (!string.IsNullOrWhiteSpace(developmentPython))
        {
            string? developmentDirectory = Environment.GetEnvironmentVariable("GETITTAXED_ENGINE_DIR");
            developmentDirectory = string.IsNullOrWhiteSpace(developmentDirectory)
                ? directories.FirstOrDefault(path => File.Exists(Path.Combine(path, "getittaxed", "__init__.py")))
                : Path.GetFullPath(developmentDirectory);
            if (developmentDirectory is null || !Directory.Exists(developmentDirectory))
            {
                throw new EngineException("engine_missing", "The development engine directory could not be found.");
            }
            return (developmentPython, developmentDirectory);
        }

        foreach (string directory in directories)
        {
            string bundledPython = BundledInterpreter(directory);
            if (File.Exists(bundledPython) && File.Exists(Path.Combine(directory, "getittaxed", "__init__.py")))
            {
                return (bundledPython, directory);
            }
        }
        throw new EngineException("engine_missing", "The private audit engine is missing. Check the installation and reconnect.");
    }

    internal async Task<JsonObject> RequestAsync(string method, JsonObject? parameters = null, TimeSpan? timeout = null)
    {
        EnsureConnected();
        var id = Guid.NewGuid().ToString("N");
        string payload = JsonSerializer.Serialize(new { id, method, @params = parameters ?? new JsonObject() });
        if (Encoding.UTF8.GetByteCount(payload) > MaxRequestBytes)
        {
            throw new EngineException("request_size", "This request exceeds the one-megabyte engine message limit.");
        }

        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);
        deadline.CancelAfter(timeout ?? TimeSpan.FromSeconds(45));
        CancellationToken token = deadline.Token;
        bool slotTaken = false;
        try
        {
            await requestSlots.WaitAsync(token).ConfigureAwait(false);
            slotTaken = true;
            EnsureConnected();
            var completion = new TaskCompletionSource<JsonObject>(TaskCreationOptions.RunContinuationsAsynchronously);
            pending[id] = completion;
            await writeGate.WaitAsync(token).ConfigureAwait(false);
            try
            {
                await process.StandardInput.WriteLineAsync(payload.AsMemory(), token).ConfigureAwait(false);
                await process.StandardInput.FlushAsync(token).ConfigureAwait(false);
            }
            catch (Exception exception) when (exception is IOException or ObjectDisposedException or OperationCanceledException)
            {
                // A write can stop halfway through a line. End this transport before another message uses it.
                BreakConnection("The audit engine input closed. Reconnect to restore the workspace.");
                throw new EngineException("engine_input", "The audit engine could not receive the request.");
            }
            finally
            {
                writeGate.Release();
            }
            return await completion.Task.WaitAsync(token).ConfigureAwait(false);
        }
        catch (OperationCanceledException) when (!lifetime.IsCancellationRequested)
        {
            throw new EngineException("request_timeout", "The audit engine did not answer in time. Refresh the relevant screen to check its current state.");
        }
        catch (OperationCanceledException)
        {
            throw new EngineException("engine_closed", "The audit engine connection closed.");
        }
        finally
        {
            pending.TryRemove(id, out _);
            if (slotTaken)
            {
                requestSlots.Release();
            }
        }
    }

    private void EnsureConnected()
    {
        if (Volatile.Read(ref closing) != 0 || Volatile.Read(ref broken) != 0)
        {
            throw new EngineException("engine_closed", "The audit engine connection is closed. Reconnect to continue.");
        }
    }

    private async Task ReadStdoutAsync()
    {
        try
        {
            while (await process.StandardOutput.ReadLineAsync(lifetime.Token).ConfigureAwait(false) is { } line)
            {
                if (JsonNode.Parse(line) is not JsonObject message)
                {
                    throw new JsonException();
                }
                if (message["id"] is JsonValue idNode && idNode.TryGetValue<string>(out string? id)
                    && id is not null && pending.TryGetValue(id, out var completion))
                {
                    if (message["ok"]?.GetValue<bool>() is true && message["result"] is JsonObject result)
                    {
                        completion.TrySetResult(result);
                    }
                    else if (message["ok"]?.GetValue<bool>() is false && message["error"] is JsonObject error)
                    {
                        completion.TrySetException(new EngineException(
                            error["code"]?.GetValue<string>() ?? "engine_error",
                            error["message"]?.GetValue<string>() ?? "The audit engine rejected the request."));
                    }
                    else
                    {
                        throw new JsonException();
                    }
                }
                else if (message["event"] is JsonValue eventNode && eventNode.TryGetValue<string>(out string? eventName)
                         && eventName is not null && message["data"] is JsonObject data)
                {
                    EventReceived?.Invoke(new EngineEvent(eventName, message["run_id"]?.GetValue<string>(), data));
                }
            }
            if (!lifetime.IsCancellationRequested)
            {
                BreakConnection("The audit engine stopped. Reconnect to inspect saved runs.");
            }
        }
        catch (OperationCanceledException) when (lifetime.IsCancellationRequested)
        {
        }
        catch (Exception exception) when (exception is JsonException or InvalidOperationException or IOException or ObjectDisposedException)
        {
            BreakConnection("The audit engine connection closed or returned an invalid message. Reconnect to continue.");
        }
    }

    private async Task DrainStderrAsync()
    {
        // Stderr is untrusted and may contain paths or credentials. Drain it without storing or displaying it.
        var buffer = new char[4096];
        try
        {
            while (await process.StandardError.ReadAsync(buffer.AsMemory(), lifetime.Token).ConfigureAwait(false) > 0)
            {
            }
        }
        catch (Exception exception) when (exception is OperationCanceledException or IOException or ObjectDisposedException)
        {
        }
        finally
        {
            Array.Clear(buffer);
        }
    }

    private void BreakConnection(string message)
    {
        if (Interlocked.Exchange(ref broken, 1) != 0 || Volatile.Read(ref closing) != 0)
        {
            return;
        }
        foreach (var completion in pending.Values)
        {
            completion.TrySetException(new EngineException("engine_closed", message));
        }
        lifetime.Cancel();
        Disconnected?.Invoke(message);
    }

    public ValueTask DisposeAsync()
    {
        lock (shutdownLock)
        {
            shutdown ??= ShutdownAsync();
            return new ValueTask(shutdown);
        }
    }

    private async Task ShutdownAsync()
    {
        Interlocked.Exchange(ref closing, 1);
        lifetime.Cancel();
        Task closeInput = CloseInputAsync();
        try
        {
            await closeInput.WaitAsync(TimeSpan.FromSeconds(1)).ConfigureAwait(false);
        }
        catch (TimeoutException)
        {
        }

        try
        {
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(12));
            await process.WaitForExitAsync(timeout.Token).ConfigureAwait(false);
        }
        catch (OperationCanceledException)
        {
            try
            {
                process.Kill(entireProcessTree: true);
                using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(2));
                await process.WaitForExitAsync(timeout.Token).ConfigureAwait(false);
            }
            catch (Exception exception) when (exception is InvalidOperationException or OperationCanceledException
                                               or System.ComponentModel.Win32Exception)
            {
            }
        }
        finally
        {
            process.Dispose();
            try
            {
                await Task.WhenAll(stdoutReader, stderrReader, closeInput)
                    .WaitAsync(TimeSpan.FromSeconds(2)).ConfigureAwait(false);
            }
            catch (TimeoutException)
            {
            }
        }
    }

    private async Task CloseInputAsync()
    {
        await writeGate.WaitAsync().ConfigureAwait(false);
        try
        {
            await process.StandardInput.DisposeAsync().ConfigureAwait(false);
        }
        catch (Exception exception) when (exception is IOException or InvalidOperationException or ObjectDisposedException)
        {
        }
        finally
        {
            writeGate.Release();
        }
    }
}
