namespace GetItTaxed.Desktop;

// Measured UI dispatcher delay and styling duration, not a GPU benchmark.
// A single slow event or a suspended/minimized window cannot suppress
// optional effects. Recovery has its own hysteresis; no settings are saved.
internal sealed class AdaptiveResponsiveness
{
    internal const int SlowSamplesToConstrain = 2;
    internal const int HealthySamplesToRecover = 4;
    private int slow, healthy;
    internal bool Constrained { get; private set; }

    internal bool Observe(double interval, double duration, double expected, bool active)
    {
        if (!active || !double.IsFinite(interval) || !double.IsFinite(duration)
            || !double.IsFinite(expected) || expected<=0 || interval<0 || duration<0
            || interval>expected*8)
        {
            slow=healthy=0;
            return Constrained;
        }
        bool delayed=interval-expected>=250 || duration>=120;
        bool responsive=interval-expected<=80 && duration<=45;
        if (delayed)
        {
            healthy=0;
            if (++slow>=SlowSamplesToConstrain) { Constrained=true; slow=SlowSamplesToConstrain; }
        }
        else
        {
            slow=0;
            if (Constrained && responsive)
            {
                if (++healthy>=HealthySamplesToRecover) { Constrained=false; healthy=0; }
            }
            else healthy=0;
        }
        return Constrained;
    }
}
