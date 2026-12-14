using GetItTaxed.Desktop;

namespace GetItTaxed.CrossPlatform.Tests;

internal static class ResourcePolicyChecks
{
    private static void Equal(bool expected, bool actual)
    {
        if (expected != actual)
            throw new InvalidOperationException("Adaptive resource-pressure state was unexpected.");
    }

    internal static int Run()
    {
        var policy = new AdaptiveResourcePolicy();
        Equal(false, policy.Observe(null, null));
        Equal(false, policy.Observe(.6, .3));
        Equal(true, policy.Observe(.94, .2));
        Equal(true, policy.Observe(.72, .4));
        Equal(true, policy.Observe(.73, null));
        Equal(true, policy.Observe(.70, .4));
        Equal(true, policy.Observe(.80, .4)); // marginal telemetry resets recovery
        Equal(true, policy.Observe(.70, .2));
        Equal(true, policy.Observe(.70, .2));
        Equal(false, policy.Observe(.70, .2));
        Equal(true, policy.Observe(null, .92));
        Equal(true, policy.Observe(double.NaN, .2));
        Equal(true, policy.Observe(-1, .2));
        Equal(true, policy.Observe(.75, .75));
        Equal(true, policy.Observe(.75, .75));
        Equal(false, policy.Observe(.75, .75));
        Console.WriteLine("Passed 16 deterministic adaptive resource-policy assertions.");
        return 0;
    }
}
