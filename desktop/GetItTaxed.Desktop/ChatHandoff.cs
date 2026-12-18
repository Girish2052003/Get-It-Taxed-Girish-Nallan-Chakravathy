using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace GetItTaxed.Desktop;

// Parse a private engine response, never a URL supplied by the page. Only the
// bare document address crosses into WebView2. Keep the token out of logs,
// browser history, persisted settings, navigation and any web messages.
internal sealed class ChatHandoff
{
    private readonly string token, local;
    internal string Origin { get; }
    internal string Document => Origin + "/desktop";

    private ChatHandoff(string origin, int port, string token)
    {
        Origin = origin;
        local = "http://127.0.0.1:" + port.ToString(CultureInfo.InvariantCulture) + "/v1/";
        this.token = token;
    }

    internal static bool IsSite(string origin) => origin is { Length: <= 170 } && Regex.IsMatch(origin,
        @"\Ahttps://get-it-taxed-chat(?:-[0-9]{1,45})?\.[a-z0-9]{1,63}\.chatgpt\.site\z");

    internal static ChatHandoff? Parse(string url)
    {
        const string separator = "/#bridge=";
        if (url is null || url.Length > 240) return null;
        int split = url.IndexOf(separator, StringComparison.Ordinal);
        if (split <= 0 || !IsSite(url[..split])) return null;
        var match = Regex.Match(url[(split + separator.Length)..], @"\A([1-9][0-9]{3,4})\.([A-Za-z0-9_-]{43})\z");
        return match.Success && int.TryParse(match.Groups[1].Value, NumberStyles.None,
            CultureInfo.InvariantCulture, out int port) && port is >= 1024 and <= 65535
            ? new ChatHandoff(url[..split], port, match.Groups[2].Value) : null;
    }

    // Only the pinned document receives native messages. These other hosts
    // are navigable solely to finish the provider's own interactive sign-in.
    internal bool CanNavigate(string url) =>
        Uri.TryCreate(url, UriKind.Absolute, out var uri) && uri.Scheme == "https" &&
        uri.IsDefaultPort && uri.UserInfo.Length == 0 &&
        (uri.GetLeftPart(UriPartial.Authority) == Origin || uri.Host is
            "chatgpt.com" or "openai.com" or "platform.openai.com" or "auth.openai.com" or "auth0.openai.com" or "auth.chatgpt.com" or
            "accounts.google.com" or "login.live.com" or "login.microsoftonline.com" or
            "appleid.apple.com" or "account.apple.com");

    private static readonly HttpClient Loopback = new(new SocketsHttpHandler
    {
        UseProxy = false, AllowAutoRedirect = false, UseCookies = false,
        AutomaticDecompression = DecompressionMethods.None,
        PooledConnectionLifetime = TimeSpan.Zero
    })
    {
        Timeout = Timeout.InfiniteTimeSpan,
        MaxResponseContentBufferSize = 2 * 1024 * 1024
    };

    internal HttpRequestMessage Request(string route, JsonElement data)
    {
        if (route is not ("ping" or "call") || data.ValueKind != JsonValueKind.Object ||
            (route == "ping" && data.EnumerateObject().Any())) throw new InvalidDataException();
        byte[] body = Encoding.UTF8.GetBytes(data.GetRawText());
        if (body.Length > 1024 * 1024) throw new InvalidDataException();
        var request = new HttpRequestMessage(HttpMethod.Post, local + route) { Content = new ByteArrayContent(body) };
        request.Headers.Add("Origin", Origin);
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", token);
        request.Headers.ConnectionClose = true;
        request.Content.Headers.ContentType = new MediaTypeHeaderValue("application/json");
        return request;
    }

    // A single attempt per message. The engine alone owns operation discovery,
    // UUID replay rejection, permission checks, cancellation and action deadlines.
    internal async Task<JsonElement> ForwardAsync(string route, JsonElement data, CancellationToken cancel)
    {
        using var request = Request(route, data);
        using var response = await Loopback.SendAsync(request, cancel).ConfigureAwait(false);
        response.EnsureSuccessStatusCode();
        if (response.Content.Headers.ContentType?.MediaType != "application/json") throw new InvalidDataException();
        var payload = JsonSerializer.Deserialize<JsonElement>(
            await response.Content.ReadAsByteArrayAsync(cancel).ConfigureAwait(false));
        if (payload.ValueKind != JsonValueKind.Object) throw new InvalidDataException();
        return payload;
    }
}

// One user-approved account per private Site and remembered engine grant.
// A fresh grant changes the entropy even if the previous file survived a crash.
// WebView2 owns provider cookies. We never read or export them.
internal sealed class ChatAccountPin
{
    private readonly string path;
    private readonly byte[] entropy;
    internal string ProfileName { get; }
    internal bool Remember { get; }
    internal string? Account { get; private set; }

    internal ChatAccountPin(string folder, string origin, string grantId, bool remember)
    {
        if (remember && !Regex.IsMatch(grantId, @"\A[0-9a-f]{32}\z")) throw new InvalidDataException();
        Remember = remember;
        entropy = SHA256.HashData(Encoding.UTF8.GetBytes(origin + "\n" + grantId));
        ProfileName = "Chat" + Convert.ToHexString(entropy.AsSpan(0, 16));
        path = FilePath(folder);
        if (!remember) return;
        try
        {
            var file = new FileInfo(path);
            if (!file.Exists || file.Length > 4096 || file.Attributes.HasFlag(FileAttributes.ReparsePoint)) return;
            string saved = Encoding.ASCII.GetString(ProtectedData.Unprotect(File.ReadAllBytes(path),
                entropy, DataProtectionScope.CurrentUser));
            if (ValidAccount(saved)) Account = saved;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or CryptographicException)
        {
            // Missing, corrupt or re-keyed state always needs interactive approval.
        }
    }

    internal static bool ValidAccount(string value) => Regex.IsMatch(value, @"\A[0-9a-f]{64}\z");
    private static string FilePath(string folder) => Path.Combine(folder, "chat-account.dpapi");

    internal void Approve(string account)
    {
        if (!ValidAccount(account) || Account is not null) throw new InvalidDataException();
        if (Remember)
        {
            byte[] data = ProtectedData.Protect(Encoding.ASCII.GetBytes(account), entropy, DataProtectionScope.CurrentUser);
            string temporary = path + "." + Guid.NewGuid().ToString("N");
            try
            {
                using (var stream = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                    stream.Write(data);
                File.Move(temporary, path, true);
            }
            finally { File.Delete(temporary); }
        }
        Account = account;
    }

    internal static void Forget(string folder)
    {
        try { File.Delete(FilePath(folder)); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            // The engine also invalidates the grant. A subsequent one cannot reuse this file.
        }
    }
}
