using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;

namespace GetItTaxed.Desktop;

// Used only by explicit synthetic desktop acceptance probes. Every request
// fails with 503; this is a transport/recovery test, never model inference.
internal sealed class UnavailableModelProbe : IAsyncDisposable
{
    private readonly TcpListener listener = new(IPAddress.Loopback, 0);
    private readonly CancellationTokenSource stopped = new();
    private readonly Task server;
    internal string Endpoint { get; }
    internal int Calls => Volatile.Read(ref calls);
    private int calls;

    internal UnavailableModelProbe()
    {
        listener.Start();
        Endpoint = $"http://127.0.0.1:{((IPEndPoint)listener.LocalEndpoint).Port}/v1";
        server = ServeAsync();
    }

    private async Task ServeAsync()
    {
        try
        {
            while (!stopped.IsCancellationRequested)
            {
                using var connection = await listener.AcceptTcpClientAsync(stopped.Token);
                await using var stream = connection.GetStream();
                using var reader = new StreamReader(stream, Encoding.UTF8, leaveOpen: true);
                string? line;
                do { line = await reader.ReadLineAsync(stopped.Token); } while (!string.IsNullOrEmpty(line));
                Interlocked.Increment(ref calls);
                byte[] response = Encoding.ASCII.GetBytes("HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                await stream.WriteAsync(response, stopped.Token);
                await stream.FlushAsync(stopped.Token);
            }
        }
        catch (Exception exception) when (stopped.IsCancellationRequested && exception is OperationCanceledException or SocketException or ObjectDisposedException) { }
    }

    public async ValueTask DisposeAsync()
    {
        stopped.Cancel(); listener.Stop();
        try { await server; }
        finally { stopped.Dispose(); }
    }
}
