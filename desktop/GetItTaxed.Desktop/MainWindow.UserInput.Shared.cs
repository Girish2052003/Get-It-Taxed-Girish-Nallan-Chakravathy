namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Authored, actionable validation belongs in the notice after credential
    // redaction. Unexpected InvalidOperationException failures stay generic.
    // Preserve the shared form contracts that catch invalid user operations.
    private sealed class UserInputException(string message) : InvalidOperationException(message);
}
