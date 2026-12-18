using System.IO;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;

namespace GetItTaxed.Desktop;

internal interface IChatAccountHost : IDisposable
{
    FrameworkElement View { get; }
    Task ConnectAsync(string handoffUrl, bool remember, bool autoReconnect, string grantId = "");
    bool AutoReconnect { get; set; }
    bool IsOnline { get; }
    bool NeedsAttention { get; }
    string Status { get; }
    event Action? Changed;
    void Stop(bool forget = false);
}

// The WebView is a child of Connections for the window's entire lifetime.
// A Windows timer wakes the private queue even when the page is collapsed,
// another workspace is visible or the app is in the notification area.
internal sealed partial class ChatAccountHost : IChatAccountHost
{
    private readonly string folder;
    private readonly Action<CoreWebView2>? isolate;
    private readonly Grid panel = new() { Height = 410, Margin = new Thickness(0, 6, 0, 8) };
    private readonly DispatcherTimer pulse = new() { Interval = TimeSpan.FromSeconds(2) };
    private WebView2? browser;
    private ChatHandoff? link;
    private ChatAccountPin? pin;
    private CancellationTokenSource? document;
    private string? pendingAccount;
    private bool enabled, autoReconnect, disposed;
    private long nextLoad, lastContact;
    private int backoff = 2;

    internal ChatAccountHost() : this(EngineClient.DataDirectory, null) { }

    private ChatAccountHost(string folder, Action<CoreWebView2>? isolate)
    {
        this.folder = folder;
        this.isolate = isolate;
        pulse.Tick += Tick;
    }

    public FrameworkElement View => panel;
    public bool IsOnline { get; private set; }
    public bool NeedsAttention { get; private set; }
    public string Status { get; private set; } = "";
    public event Action? Changed;
    public bool AutoReconnect
    {
        get => autoReconnect;
        set
        {
            if (value == autoReconnect) return;
            autoReconnect = value;
            if (enabled) Send(new { type = "policy", autoReconnect });
            else if (nextLoad != 0) Retry();
        }
    }

    private void State(string message, bool attention = true, bool online = false)
    {
        if (Status == message && NeedsAttention == attention && IsOnline == online) return;
        Status = message;
        NeedsAttention = attention;
        IsOnline = online;
        Changed?.Invoke();
    }

    public async Task ConnectAsync(string handoffUrl, bool remember, bool autoReconnect, string grantId = "")
    {
        if (disposed) return;
        Stop();
        try
        {
            link = ChatHandoff.Parse(handoffUrl) ?? throw new InvalidDataException();
            pin = new ChatAccountPin(folder, link.Origin, grantId, remember);
            this.autoReconnect = autoReconnect;
            pulse.Start();
            await LoadAsync();
        }
        catch (Exception ex) when (ex is IOException or InvalidDataException or ArgumentException or CryptographicException)
        {
            Stop();
            State("The app could not verify this connection. Disconnect ChatGPT and connect again.");
        }
    }

    private async Task LoadAsync()
    {
        if (disposed || link is null || pin is null) return;
        nextLoad = 0;
        CloseBrowser(false);
        State("Opening your private ChatGPT connection…");
        WebView2? view = null;
        try
        {
            view = new WebView2
            {
                CreationProperties = new CoreWebView2CreationProperties
                {
                    UserDataFolder = Path.Combine(folder, "ChatWebView"),
                    ProfileName = pin.ProfileName,
                    IsInPrivateModeEnabled = !pin.Remember
                }
            };
            browser = view;
            panel.Children.Add(view);
            await view.EnsureCoreWebView2Async();
            if (view != browser || link is null) return;
            var core = view.CoreWebView2;
            core.Settings.AreDevToolsEnabled = false;
            core.Settings.AreDefaultContextMenusEnabled = false;
            core.Settings.AreDefaultScriptDialogsEnabled = false;
            core.Settings.AreHostObjectsAllowed = false;
            core.Settings.IsPasswordAutosaveEnabled = false;
            core.Settings.IsGeneralAutofillEnabled = false;
            core.Settings.IsWebMessageEnabled = true;
            view.AllowExternalDrop = false;
            core.DownloadStarting += (_, e) => e.Cancel = true;
            core.PermissionRequested += (_, e) => e.State = CoreWebView2PermissionState.Deny;
            core.NewWindowRequested += (_, e) =>
            {
                e.Handled = true;
                if (view == browser && !enabled) State("This sign-in needs a separate window. Use Open temporary tab.");
            };
            core.NavigationStarting += (_, e) =>
            {
                if (view != browser || link is null || !link.CanNavigate(e.Uri))
                {
                    e.Cancel = true;
                    if (view == browser && !enabled) State("Sign-in left the approved site. Use Open temporary tab.");
                    return;
                }
                InvalidateDocument();
                nextLoad = 0;
                State(e.Uri == link.Document ? "Checking the signed-in account…" :
                    "Finish sign-in at " + new Uri(e.Uri).Host + ". If sign-in is unavailable, use Open temporary tab.");
            };
            core.ContentLoading += (_, e) =>
            {
                if (view != browser || link is null || e.IsErrorPage) return;
                InvalidateDocument();
                if (core.Source == link.Document) document = new CancellationTokenSource();
            };
            core.SourceChanged += (_, _) =>
            {
                if (view != browser || core.Source == link?.Document || document is null) return;
                InvalidateDocument();
                State("The connection page changed. Reconnect in Windows.");
            };
            core.NavigationCompleted += (_, e) =>
            {
                if (view != browser || e.WebErrorStatus == CoreWebView2WebErrorStatus.OperationCanceled) return;
                if (!e.IsSuccess || e.HttpStatusCode >= 500) Retry();
                else if (e.HttpStatusCode >= 400)
                {
                    InvalidateDocument();
                    State("Check this account’s private Site and update it for in-app access. You can use Open temporary tab.");
                }
            };
            core.ProcessFailed += (_, e) =>
            {
                if (view == browser && e.ProcessFailedKind is CoreWebView2ProcessFailedKind.BrowserProcessExited
                    or CoreWebView2ProcessFailedKind.RenderProcessExited) Retry();
            };
            core.WebMessageReceived += Message;
            isolate?.Invoke(core);
            core.Navigate(link.Document);
        }
        catch (Exception ex) when (BrowserError(ex) || ex is IOException or UnauthorizedAccessException or
            WebView2RuntimeNotFoundException or DllNotFoundException or BadImageFormatException or
            ArgumentException or TypeInitializationException)
        {
            if (browser != view) return;
            CloseBrowser(false);
            State("Windows couldn’t open the sign-in panel. Install or update Microsoft Edge WebView2 Runtime, then retry. You can also use Open temporary tab.");
        }
    }

    private void Retry()
    {
        InvalidateDocument();
        nextLoad = Environment.TickCount64 + backoff * 1000;
        backoff = Math.Min(30, 2 * backoff);
        State(autoReconnect ? "The private Site is unreachable. Retrying automatically." :
            "The private Site is unreachable. Check your network and reconnect.");
    }

    private async void Tick(object? sender, EventArgs e)
    {
        long now = Environment.TickCount64;
        if (nextLoad != 0 && autoReconnect && now >= nextLoad) await LoadAsync();
        else if (enabled)
        {
            if (IsOnline && now - lastContact > 30000)
                State("Checking contact with your private Site…", false);
            Send(new { type = "tick" });
        }
    }

    private static bool BrowserError(Exception ex) => ex is COMException or InvalidOperationException or NotSupportedException;

    private void Send(object message)
    {
        if (document is null || browser is null || link is null) return;
        try
        {
            var core = browser.CoreWebView2;
            if (core.Source == link.Document) core.PostWebMessageAsJson(JsonSerializer.Serialize(message));
        }
        catch (Exception ex) when (BrowserError(ex)) { Retry(); }
    }

    private static string Field(JsonElement data, string key) =>
        data.ValueKind == JsonValueKind.Object && data.TryGetProperty(key, out var item) &&
        item.ValueKind == JsonValueKind.String ? item.GetString()! : "";

    private async void Message(object? sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        try
        {
            // Validate both the originating top-level page and the current page.
            // A navigation also cancels all replies destined for the old document.
            if (link is null || pin is null || document is null || browser is null ||
                sender != browser.CoreWebView2 || e.Source != link.Document ||
                browser.CoreWebView2.Source != link.Document) return;
            string json = e.WebMessageAsJson;
            if (json.Length > 2 * 1024 * 1024) return;
            using var parsed = JsonDocument.Parse(json);
            var message = parsed.RootElement;
            string account = Field(message, "account");
            switch (Field(message, "type"))
            {
                case "ready" when !enabled && ChatAccountPin.ValidAccount(account):
                    if (pin.Account is null)
                    {
                        pendingAccount = account;
                        State("Check the signed-in account, then choose Connect this account.");
                        Send(new { type = "approve" });
                    }
                    else if (pin.Account == account) StartDocument();
                    else
                    {
                        InvalidateDocument();
                        State("A different account signed in. Disconnect ChatGPT before linking a new account.");
                    }
                    break;
                case "approved" when !enabled && account == pendingAccount && pin.Account is null:
                    pin.Approve(account);
                    StartDocument();
                    break;
                case "desktop-call" when enabled:
                    await RelayAsync(message, document.Token);
                    break;
                case "online" when enabled:
                    lastContact = Environment.TickCount64;
                    backoff = 2;
                    State("Connected through this app.", false, true);
                    break;
                case "offline" when enabled:
                    State(autoReconnect ? "Contact interrupted. Retrying automatically." :
                        "Contact interrupted. Check the network and reconnect.", !autoReconnect);
                    break;
                case "reauth" when enabled:
                    InvalidateDocument();
                    State("ChatGPT needs you to sign in again.");
                    break;
                case "stopped" when enabled:
                    InvalidateDocument();
                    State("The session ended or another PC connected. Reconnect from Windows.");
                    break;
            }
        }
        catch (JsonException) { }
        catch (Exception ex) when (ex is IOException or InvalidDataException or UnauthorizedAccessException or CryptographicException)
        {
            InvalidateDocument();
            State("Windows could not save approval. Check your local profile and reconnect.");
        }
        catch (Exception ex) when (BrowserError(ex)) { Retry(); }
    }

    private void StartDocument()
    {
        enabled = true;
        pendingAccount = null;
        State("Checking this PC and the private Site…", false);
        Send(new { type = "start", autoReconnect });
    }

    private async Task RelayAsync(JsonElement message, CancellationToken token)
    {
        string id = Field(message, "id"), route = Field(message, "route");
        if (link is null || !Guid.TryParseExact(id, "D", out _) ||
            !message.TryGetProperty("data", out var data)) return;
        try
        {
            var payload = await link.ForwardAsync(route, data, token);
            if (!token.IsCancellationRequested)
                Send(new { type = "desktop-result", id, ok = true, payload });
        }
        catch (Exception ex) when (ex is IOException or InvalidDataException or HttpRequestException or JsonException or OperationCanceledException)
        {
            if (!token.IsCancellationRequested) Send(new { type = "desktop-result", id, ok = false });
        }
    }

    private void InvalidateDocument()
    {
        enabled = false;
        pendingAccount = null;
        document?.Cancel();
        document?.Dispose();
        document = null;
    }

    private void CloseBrowser(bool forget)
    {
        InvalidateDocument();
        var view = browser;
        if (view is null) return;
        browser = null;
        try
        {
            if (view.CoreWebView2 is { } core)
            {
                core.WebMessageReceived -= Message;
                if (forget && pin?.Remember == true) core.Profile.Delete();
            }
        }
        catch (Exception ex) when (BrowserError(ex)) { }
        finally
        {
            panel.Children.Remove(view);
            view.Dispose();
        }
    }

    public void Stop(bool forget = false)
    {
        if (enabled) Send(new { type = "stop" });
        pulse.Stop();
        CloseBrowser(forget);
        if (forget) ChatAccountPin.Forget(folder);
        link = null;
        pin = null;
        nextLoad = 0;
        backoff = 2;
        State("", false);
    }

    public void Dispose()
    {
        disposed = true;
        Stop();
        pulse.Tick -= Tick;
    }
}
