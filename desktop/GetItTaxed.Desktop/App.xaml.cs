using System.Security.Cryptography;
using System.Text;
using System.Windows;
using System.Windows.Threading;

namespace GetItTaxed.Desktop;

public partial class App : Application
{
    private Mutex? instance;

    protected override void OnStartup(StartupEventArgs args)
    {
        base.OnStartup(args);
        bool smokeTest = args.Args.Contains("--smoke-test", StringComparer.Ordinal);
        if (!smokeTest)
        {
            string userScope = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(EngineClient.DataDirectory)));
            instance = new Mutex(initiallyOwned: true, $@"Local\GetItTaxed.Desktop.{userScope}", out bool created);
            if (!created)
            {
                instance.Dispose();
                instance = null;
                MessageBox.Show("Get It Taxed is already open for this user.", "Get It Taxed",
                    MessageBoxButton.OK, MessageBoxImage.Information);
                Shutdown(0);
                return;
            }
        }
        var window = new MainWindow(smokeTest);
        MainWindow = window;
        window.Show();

        if (smokeTest)
        {
            window.Dispatcher.BeginInvoke(DispatcherPriority.ApplicationIdle, new Action(() => Shutdown(0)));
        }
    }

    protected override void OnExit(ExitEventArgs args)
    {
        instance?.ReleaseMutex();
        instance?.Dispose();
        base.OnExit(args);
    }
}
