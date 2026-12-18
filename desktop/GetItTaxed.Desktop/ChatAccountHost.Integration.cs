using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Threading;
using Microsoft.Web.WebView2.Core;

namespace GetItTaxed.Desktop;

internal sealed partial class ChatAccountHost
{
    internal static bool BrowserProbeRan { get; private set; }

    // The installed integration check uses an isolated folder and synthetic
    // identity. Never open an actual Site, user profile or installed grant.
    internal static async Task ExerciseIsolatedTransportAsync()
    {
        static void Check(bool success, string failure)
        {
            if (!success) throw new InvalidOperationException(failure);
        }

        string folder = Directory.CreateTempSubdirectory("GetItTaxed-Connection-").FullName;
        try
        {
            const string origin = "https://get-it-taxed-chat.synthetic092.chatgpt.site";
            const string other = "https://get-it-taxed-chat.another.chatgpt.site";
            string grant = new string('b', 32), account = new string('f', 64), secret = new string('x', 43);
            var pin = new ChatAccountPin(folder, origin, grant, true);
            Check(pin.Account is null, "A new account was silently approved.");
            pin.Approve(account);
            Check(new ChatAccountPin(folder, origin, grant, true).Account == account &&
                  new ChatAccountPin(folder, other, grant, true).Account is null &&
                  new ChatAccountPin(folder, origin, new string('c', 32), true).Account is null &&
                  new ChatAccountPin(folder, origin, grant, false).Account is null,
                  "Saved approval did not bind to one account, Site and grant.");
            ChatAccountPin.Forget(folder);
            Check(new ChatAccountPin(folder, origin, grant, true).Account is null, "Disconnect kept account approval.");

            using var server = new TcpListener(IPAddress.Loopback, 0);
            server.Start();
            int port = ((IPEndPoint)server.LocalEndpoint).Port;
            string url = origin + "/#bridge=" + port + "." + secret;
            var handoff = ChatHandoff.Parse(url) ?? throw new InvalidOperationException("Invalid isolated handoff.");
            Check(handoff.Document == origin + "/desktop" && handoff.CanNavigate(handoff.Document) &&
                handoff.CanNavigate("https://auth.openai.com/") &&
                !handoff.CanNavigate(other) && !handoff.CanNavigate("https://chatgpt.com.example.org") &&
                !handoff.CanNavigate("https://chatgpt.com@evil.example") &&
                !handoff.CanNavigate("http://chatgpt.com") && !handoff.CanNavigate(origin + ":4431") &&
                !handoff.CanNavigate("file:///C:/"), "Unexpected embedded sign-in destination.");

            var empty = JsonSerializer.SerializeToElement(new { });
            using var request = handoff.Request("call", empty);
            Check(request.RequestUri!.AbsoluteUri == $"http://127.0.0.1:{port}/v1/call" &&
                request.Headers.Authorization?.Parameter == secret && request.Method.Method == "POST" &&
                request.Headers.GetValues("Origin").Single() == origin,
                "The local credential was not confined to the intended loopback request.");
            foreach (string route in new[] { "stop", "call?next=1", "/ping", "../admin", other })
            {
                bool blocked = false;
                try { using var invalid = handoff.Request(route, empty); }
                catch (InvalidDataException) { blocked = true; }
                Check(blocked, "The page could select an unsupported endpoint.");
            }

            // WebView2 Runtime is an optional OS component. Record when the
            // native renderer trial cannot run rather than inferring success.
            try
            {
                if (string.IsNullOrEmpty(CoreWebView2Environment.GetAvailableBrowserVersionString())) return;
            }
            catch (WebView2RuntimeNotFoundException) { return; }
            await ExerciseRendererAsync(folder, server, handoff.Document, url, grant, account);
            BrowserProbeRan = true;
        }
        finally
        {
            try { Directory.Delete(folder, true); }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { }
        }
    }

    private static async Task ExerciseRendererAsync(string folder, TcpListener server, string document,
        string url, string grant, string account)
    {
        // Simulate the account-approved /desktop document and a refresh. The
        // second page must reattach while hidden without a second approval.
        string html = $$$"""
            <!doctype html><meta charset="utf-8"><script>
            const page = 1 + Number(sessionStorage.page || 0);
            sessionStorage.page = page;
            const host = chrome.webview;
            const account = "{{{account}}}";
            host.addEventListener("message", ({data}) => {
              if (data.type === "approve" && page === 1) host.postMessage({type:"approved",account});
              if (data.type === "start" && page === 1) location.reload();
              if (data.type === "start" && page === 2)
                host.postMessage({type:"desktop-call",id:"4a21e183-426a-4a63-9053-fb4792990714",route:"ping",data:{}});
              if (data.type === "desktop-result" && data.ok && data.payload.version === "isolated")
                host.postMessage({type:"online"});
            });
            host.postMessage({type:"ready", account});
            </script>
            """;
        void Isolate(CoreWebView2 core)
        {
            core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All);
            core.WebResourceRequested += (_, e) =>
            {
                bool accepted = e.Request.Uri == document;
                var body = new MemoryStream(Encoding.UTF8.GetBytes(accepted ? html : ""));
                e.Response = core.Environment.CreateWebResourceResponse(body,
                    accepted ? 200 : 403, accepted ? "OK" : "Denied", "Content-Type: text/html\r\nCache-Control: no-store");
            };
        }

        using var host = new ChatAccountHost(folder, Isolate);
        var window = new Window
        {
            Content = host.View, Width = 480, Height = 450, ShowActivated = false,
            ShowInTaskbar = false, Opacity = 0
        };
        try
        {
            window.Show();
            await window.Dispatcher.InvokeAsync(() => { }, DispatcherPriority.Loaded);
            window.Hide();
            host.View.Visibility = Visibility.Collapsed;
            using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(25));
            await host.ConnectAsync(url, true, true, grant).WaitAsync(deadline.Token);
            using var client = await server.AcceptTcpClientAsync(deadline.Token);
            var stream = client.GetStream();
            using var reader = new StreamReader(stream, Encoding.ASCII);
            if (await reader.ReadLineAsync(deadline.Token) != "POST /v1/ping HTTP/1.1")
                throw new InvalidOperationException("Unexpected local method or route.");
            while (await reader.ReadLineAsync(deadline.Token) is { Length: > 0 }) { }
            var body = new char[2];
            await reader.ReadBlockAsync(body, deadline.Token);
            if (new string(body) != "{}") throw new InvalidOperationException("Unexpected ping body.");
            const string response = "{\"version\":\"isolated\"}";
            await stream.WriteAsync(Encoding.ASCII.GetBytes("HTTP/1.1 200 OK\r\nConnection: close\r\n" +
                "Content-Type: application/json\r\nContent-Length: " + response.Length + "\r\n\r\n" + response),
                deadline.Token);
            while (!host.IsOnline) await Task.Delay(50, deadline.Token);
            host.Stop(true);
            if (host.IsOnline || host.browser is not null || host.link is not null)
                throw new InvalidOperationException("The private connection survived disconnection.");
        }
        catch (OperationCanceledException)
        {
            throw new InvalidOperationException("The isolated embedded sign-in or refresh did not complete. " + host.Status);
        }
        finally { window.Close(); }
    }
}
