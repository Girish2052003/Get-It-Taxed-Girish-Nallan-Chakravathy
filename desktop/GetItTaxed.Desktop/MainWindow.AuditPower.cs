using System.Runtime.InteropServices;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly AuditIdlePolicy auditIdle = new();

    // RefreshRunAsync polls the selected engine invocation even when the
    // window is in the tray or an assistant started the audit on another page.
    // Never hold a persistent power request: a missed poll, a crash or a
    // cancelled audit must not leave the machine awake indefinitely.
    private sealed class AuditIdlePolicy
    {
        private const uint SystemRequired = 0x00000001;
        private const long IntervalMs = 15_000;
        private long nextCheck;

        [StructLayout(LayoutKind.Sequential)]
        internal struct PowerStatus
        {
            internal byte ACLineStatus, BatteryFlag, BatteryLifePercent, SystemStatusFlag;
            internal uint BatteryLifeTime, BatteryFullLifeTime;
        }

        [DllImport("kernel32.dll", ExactSpelling = true)]
        [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
        private static extern bool GetSystemPowerStatus(out PowerStatus status);

        [DllImport("kernel32.dll", ExactSpelling = true)]
        [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
        private static extern uint SetThreadExecutionState(uint flags);

        private readonly Func<PowerStatus?> read;
        private readonly Func<uint, uint> pulse;

        internal AuditIdlePolicy() : this(
            () => GetSystemPowerStatus(out var value) ? value : null, SetThreadExecutionState) { }

        internal AuditIdlePolicy(Func<PowerStatus?> read, Func<uint, uint> pulse)
        {
            this.read = read;
            this.pulse = pulse;
        }

        internal bool Observe(string selected, JsonObject snapshot, long sent, long now)
        {
            if (now < nextCheck || now < sent || now - sent >= IntervalMs ||
                string.IsNullOrEmpty(selected) || snapshot.Text("run_id") != selected ||
                !snapshot.Flag("invocation_active") || !IsActiveStatus(snapshot.Text("status")) ||
                snapshot.Flag("configuration_update_pending") || snapshot["pause"] is not null ||
                snapshot.Flag("demonstration") || snapshot.Flag("model_acceptance")) return false;
            nextCheck = now + IntervalMs;
            try
            {
                // Skip unknown/missing power information, battery saver, and
                // low or critical battery indications even if AC is present.
                if (read() is not PowerStatus power || power.ACLineStatus != 1 ||
                    power.SystemStatusFlag != 0 || (power.BatteryFlag & 0x06) != 0) return false;
                // Without ES_CONTINUOUS this resets the system idle timer once.
                // Display sleep, user-initiated sleep and OS policy remain intact.
                return pulse(SystemRequired) != 0;
            }
            catch (Exception ex) when (ex is DllNotFoundException or EntryPointNotFoundException or BadImageFormatException)
            {
                return false;
            }
        }
    }
}
