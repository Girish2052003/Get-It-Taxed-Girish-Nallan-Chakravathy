using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private sealed partial class ConnectionsView
    {
        private readonly IChatAccountHost account;
        private readonly StackPanel accountPanelHost;
        private readonly TextBlock tabHint;
        internal readonly Button LinkChat, Pause;
        internal readonly CheckBox UseTray;
        private bool restorePending = true, attached, signingIn;

        private void AccountChanged()
        {
            if (closed) return;
            if (!Dispatcher.CheckAccess()) { _ = Dispatcher.InvokeAsync(AccountChanged); return; }
            if (account.IsOnline) signingIn = false;
            Render();
        }

        private void StopHost(bool forget)
        {
            attached = signingIn = false;
            account.Stop(forget);
        }

        private void AcceptChatStatus(JsonObject result)
        {
            chatStatus = result;
            if (attached && (!result.Flag("active") || result.Flag("paused") || result.Flag("expired")))
                StopHost(!result.Flag("paused"));
            if (attached) account.AutoReconnect = result.Flag("auto_reconnect");
        }

        private void RenderChat(bool available, bool stale, bool localContact)
        {
            bool remembered = chatStatus.Flag("remembered");
            bool active = chatStatus.Flag("active");
            bool paused = chatStatus.Flag("paused");
            bool expired = chatStatus.Flag("expired");
            bool temporary = active && !remembered;
            bool unknown = stale || chatStatus is null;
            bool recent = false, verified = false;
            bool attention = attached && (account.NeedsAttention || signingIn);
            var evidence = !unknown && active ? Evidence(chatStatus!, true, out recent, out verified) : "";
            bool online = recent && (temporary || (attached && account.IsOnline));
            string state = unknown ? "Unavailable" : expired ? "Expired" : paused ? "Paused"
                : online ? "Connected" : attention ? "Check sign-in"
                : active ? (recent ? "Reconnecting" : "Waiting") : remembered ? "Ready to resume" : "Off";

            if (remembered && active && !unknown)
            {
                string timing = evidence[(evidence.IndexOf('\n') + 1)..];
                string contact = online ? evidence.Split('\n')[0].Replace("Browser connected", "Connected")
                    : attention ? "Check the account panel below" : "Waiting for ChatGPT";
                chatState.Text = contact + "\n" + timing;
            }
            else chatState.Text = unknown ? "ChatGPT status unavailable. Checking again…"
                : paused ? "Paused on this PC" : expired ? "Your time limit was reached"
                : remembered ? "Ready to resume" : temporary ? evidence : "Chat session off";

            host.AssistantSummary.Text = !loaded || stale ? "Checking connections…"
                : !status.Flag("connected") ? "ChatGPT and Codex"
                : "ChatGPT · " + (ChatAllowed ? state : "Off") + "\nCodex · " +
                    (localContact ? "Local contact" : status.Text("state") == "repair" ? "Needs repair"
                    : status.Flag("marketplace") ? "Waiting" : "Check setup");

            chatHint.Text = unknown ? "Refresh status or disconnect to revoke access."
                : temporary ? "Temporary session. Keep the browser tab open."
                : paused ? "Resume when you want to allow new requests."
                : expired ? "Review Connection preferences before connecting again."
                : online && verified ? "A tool call succeeded. Keep this PC awake and the app running."
                : online ? "Select Get It Taxed Chat on this account. Ask it to list audit modes."
                : attached && !string.IsNullOrWhiteSpace(account.Status) ? account.Status
                : remembered ? "Check your internet connection and resume on this PC."
                : "Sign in once on this PC. Use the private plugin owner’s account or choose another account below. Approval lasts until you disconnect or your chosen limit expires.";
            tabHint.Text = remembered ? "Disconnect ChatGPT before switching to a temporary browser tab."
                : "For sign-in problems, use a temporary session instead. Keep its browser tab open. This session cannot resume on startup.";
            Caption(LinkChat, remembered ? active ? "Reconnect ChatGPT" : "Resume" : "Connect ChatGPT");
            Caption(ChatStart, active && !recent && chatStatus.Text("last_contact_utc").Length > 0
                ? "Reconnect ChatGPT" : temporary ? "Reopen chat tab" : "Open temporary tab");
            LinkChat.IsEnabled = available && ChatAllowed && !unknown && !replacingFiles && !temporary;
            ChatStart.IsEnabled = available && ChatAllowed && !unknown && !replacingFiles && !remembered;
            Account.IsEnabled = !changing;
            WsVisible(siteEditor, !remembered);
            chatState.Foreground = host.BrushFor(expired ? host.Palette.Warning :
                online && verified ? host.Palette.Good : host.Palette.Text);
            WsVisible(UseTray, !remembered && !temporary && !unknown);
            UseTray.IsEnabled = available;
            WsVisible(LinkChat, !temporary && (!online || !active));
            WsVisible(Pause, remembered && active && !paused);
            WsVisible(ChatStop, active || remembered || paused || chatStatus is null);
            Pause.IsEnabled = ChatStop.IsEnabled = !revoking && ChatAllowed && host.ready;
            WsVisible((Border)accountPanelHost.Parent, attention && ChatAllowed && !replacingFiles);
            WsVisible(account.View, attention && ChatAllowed && !replacingFiles);
        }

        internal Task PauseAsync() => Pending = RunAsync("assistant.chat.pause");

        private async Task ChangeChatAsync(string method, int current)
        {
            if (method == "assistant.chat.configure")
            {
                await SavePreferencesAsync(current);
                return;
            }
            if (method is "assistant.chat.stop" or "assistant.chat.pause")
            {
                bool forget = method == "assistant.chat.stop";
                restorePending = false;
                StopHost(forget);
                var result = await request(method, new());
                if (closed || current != revision) return;
                AcceptChatStatus(result);
                feedback.Text = result.Flag("active") ? "Check ChatGPT status and try again."
                    : forget ? "ChatGPT disconnected. Codex access is unchanged."
                    : result.Flag("paused") ? "ChatGPT paused. Codex access is unchanged." : "ChatGPT is off.";
                return;
            }

            bool first = method is "assistant.chat.start" or "link";
            bool remember = method != "assistant.chat.start";
            string origin = first ? SiteOrigin.Text : chatStatus.Text("site_origin");
            if (!IsChatSite(origin))
            {
                Account.IsExpanded = true;
                feedback.Text = "Enter the exact HTTPS Site URL with no path, link fragment or extra text.";
                return;
            }
            var parameters = new JsonObject();
            if (first)
            {
                if (chatStatus.Flag("remembered") || (remember && chatStatus.Flag("active")))
                    throw new UserInputException("Disconnect ChatGPT before switching accounts.");
                parameters["confirmed"] = true;
                parameters["remember"] = remember;
                if (origin != DefaultChatSite)
                {
                    if (!(confirmSite?.Invoke(origin) ?? confirmOwner.IsChecked == true))
                    {
                        Account.IsExpanded = true;
                        feedback.Text = "Check your Site address and confirm ownership before connecting.";
                        confirmOwner.BringIntoView();
                        return;
                    }
                    if (closed || current != revision) return;
                    parameters["site_origin"] = origin;
                }
            }
            if (first && remember && !host.installationProbe)
            {
                try { host.SetBackgroundOptions(UseTray.IsChecked == true, host.StartWithWindows); }
                catch (UserInputException ex)
                {
                    feedback.Text = host.UserMessage(ex) + " Try again or clear the tray option.";
                    return;
                }
                KeepRunning.IsChecked = host.KeepRunningInTray;
            }
            restorePending = false;
            var response = await request(first ? "assistant.chat.start" : method, parameters);
            if (closed || current != revision) return;
            if (!response.Flag("active"))
            {
                await ReadChatAsync(current);
                if (current == revision && !closed) feedback.Text = "Check your saved approval before reconnecting.";
                return;
            }
            string link = response.Text("url");
            string grantId = response.Text("grant_id");
            response.Remove("url");
            response.Remove("grant_id");
            bool reconnect = chatStatus.Flag("auto_reconnect");
            try
            {
                if (!IsChatSessionLink(link, origin) ||
                    (remember && (grantId.Length != 32 || grantId.Any(c => !char.IsAsciiHexDigitLower(c)))))
                    throw new UserInputException("Invalid ChatGPT handoff.");
                if (remember)
                {
                    attached = true;
                    signingIn = first;
                    Render();
                    if (signingIn && IsVisible) accountPanelHost.BringIntoView();
                    await account.ConnectAsync(link, true, reconnect, grantId);
                    if (closed || current != revision) return;
                }
                else
                {
                    StopHost(true);
                    openTab(link);
                }
            }
            catch (Exception ex) when (ex is not OutOfMemoryException and not StackOverflowException)
            {
                // Both the Windows shell and WebView can put a sensitive URL in an exception.
                if (closed || current != revision) return;
                StopHost(true);
                var result = await request("assistant.chat.stop", new());
                if (closed || current != revision) return;
                AcceptChatStatus(result);
                feedback.Text = "Could not open a verified connection. Check sign-in and try again.";
                return;
            }
            siteEdited = false;
            confirmOwner.IsChecked = false;
            Account.IsExpanded = false;
            Browser.IsExpanded = !remember;
            await ReadChatAsync(current);
            if (closed || current != revision) return;
            feedback.Text = remember ? "" : "Allow the temporary tab to connect to this PC in your browser.";
        }
    }
}
