namespace GetItTaxed.Desktop;

// Live hardware observations affect rendering only. The profile remains the
// user's requested configuration, not a mutable record of resource pressure.
internal sealed class AdaptiveResourcePolicy
{
    internal const double Enter = .90;
    internal const double Leave = .75;
    internal const int HealthySamplesToRecover = 3;

    private int healthySamples;
    internal bool Constrained { get; private set; }

    private static bool Valid(double? value) =>
        value is double n && double.IsFinite(n) && n >= 0;

    // Ratios are measured load/limit (memory) and normalized process
    // CPU utilization. Missing telemetry is unknown, never a healthy sample.
    internal bool Observe(double? memory, double? cpu)
    {
        bool memoryKnown = Valid(memory), cpuKnown = Valid(cpu);
        if ((memoryKnown && memory!.Value >= Enter) || (cpuKnown && cpu!.Value >= Enter))
        {
            Constrained = true;
            healthySamples = 0;
        }
        else if (Constrained)
        {
            if (memoryKnown && cpuKnown && memory!.Value <= Leave && cpu!.Value <= Leave)
            {
                if (++healthySamples >= HealthySamplesToRecover)
                {
                    Constrained = false;
                    healthySamples = 0;
                }
            }
            else healthySamples = 0;
        }
        return Constrained;
    }
}
