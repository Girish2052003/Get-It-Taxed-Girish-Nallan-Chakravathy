#if WINDOWS
using System.Windows.Controls;
#else
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Only application-owned captions are localized. Source headers, report
    // values, operation keys and the user's messages must remain byte-stable.
    private sealed record ShellLanguage(string Workspace, string Audit, string History, string Providers,
        string Models, string Runtime, string Memory, string Learning, string Updates, string Diagnostics,
        string Show, string Hide, string Save, string Settings, string Send, string Analyze, string Forecast,
        string Light, string Dark, string HighContrast);

    private ShellLanguage LanguageForShell() => VisualCulture.TwoLetterISOLanguageName switch
    {
        "fi" => new("Työtila", "Tarkastus", "Historia", "Tekoälypalvelut", "Paikalliset mallit", "Suoritusasetukset",
            "Tarkastusmuisti", "Oppiminen", "Päivitykset", "Vianmääritys", "Näytä valikko", "Piilota valikko",
            "Tallenna sivupalkki", "Asetukset ja profiilit", "Lähetä", "Analysoi", "Ennusta", "Vaalea", "Tumma", "Suuri kontrasti"),
        "fr" => new("Espace de travail", "Audit", "Historique", "Fournisseurs IA", "Modèles locaux", "Exécution",
            "Mémoire d’audit", "Apprentissage", "Mises à jour", "Diagnostic", "Afficher le menu", "Masquer le menu",
            "Enregistrer la barre", "Paramètres et profils", "Envoyer", "Analyser", "Prévoir", "Clair", "Sombre", "Contraste élevé"),
        "de" => new("Arbeitsbereich", "Prüfung", "Verlauf", "KI-Anbieter", "Lokale Modelle", "Laufzeit",
            "Prüfspeicher", "Lernen", "Aktualisierungen", "Diagnose", "Menü einblenden", "Menü ausblenden",
            "Seitenleiste speichern", "Einstellungen und Profile", "Senden", "Analysieren", "Prognose", "Hell", "Dunkel", "Hoher Kontrast"),
        "es" => new("Espacio de trabajo", "Auditoría", "Historial", "Proveedores de IA", "Modelos locales", "Ejecución",
            "Memoria de auditoría", "Aprendizaje", "Actualizaciones", "Diagnóstico", "Mostrar menú", "Ocultar menú",
            "Guardar barra lateral", "Ajustes y perfiles", "Enviar", "Analizar", "Predecir", "Claro", "Oscuro", "Contraste alto"),
        "ar" => new("مساحة العمل", "التدقيق", "السجل", "مزودو الذكاء الاصطناعي", "النماذج المحلية", "إعدادات التشغيل",
            "ذاكرة التدقيق", "التعلم", "التحديثات", "التشخيص", "إظهار القائمة", "إخفاء القائمة",
            "حفظ الشريط الجانبي", "الإعدادات والملفات الشخصية", "إرسال", "تحليل", "تنبؤ", "فاتح", "داكن", "تباين عالٍ"),
        "hi" => new("कार्यस्थान", "लेखा परीक्षा", "इतिहास", "एआई प्रदाता", "स्थानीय मॉडल", "रनटाइम सेटिंग्स",
            "लेखा परीक्षा स्मृति", "सीखना", "अपडेट", "निदान", "मेन्यू दिखाएँ", "मेन्यू छिपाएँ",
            "साइडबार सहेजें", "सेटिंग्स और प्रोफ़ाइल", "भेजें", "विश्लेषण", "पूर्वानुमान", "हल्का", "गहरा", "उच्च कंट्रास्ट"),
        "ja" => new("ワークスペース", "監査", "履歴", "AI プロバイダー", "ローカルモデル", "実行設定",
            "監査メモリ", "学習", "更新", "診断", "メニューを表示", "メニューを隠す",
            "サイドバーを保存", "設定とプロファイル", "送信", "分析", "予測", "ライト", "ダーク", "ハイコントラスト"),
#if WINDOWS
        _ => new("_Workspace", "_Template audit", "Audit _history", "_Connect AI", "AI on this PC", "_Settings",
            "Audit memory", "_Learning", "_Updates", "Help & _diagnostics", "Show menu", "Hide menu",
#else
        _ => new("Workspace", "New audit", "Audit history", "AI providers", "Local models", "Settings",
            "Audit memory", "Learning", "Updates", "Help & diagnostics", "Show menu", "Hide menu",
#endif
            "Save layout", "Customize workspace", "Send", "Analyze", "Forecast", "Light", "Dark", "High contrast"),
    };

    // Keep infrequently used tools available without filling the page at startup.
    private static StackPanel OptionalSection(Panel parent, string title, string? hint = null)
    {
        return OptionalSection(parent, title, out _, hint);
    }

    private static StackPanel OptionalSection(Panel parent, string title, out Expander group, string? hint = null)
    {
        var panel = new StackPanel();
        group = new Expander { Header = title, Content = panel };
        AdaptiveName(group, title);
#if WINDOWS
        group.Margin = new System.Windows.Thickness(0, 7, 0, 5);
        if (!string.IsNullOrEmpty(hint)) panel.Children.Add(AliaHint(hint));
#else
        panel.Spacing = 8;
        group.HorizontalAlignment = Avalonia.Layout.HorizontalAlignment.Stretch;
        if (!string.IsNullOrEmpty(hint)) panel.Children.Add(Hint(hint));
#endif
        parent.Children.Add(group);
        return panel;
    }

    private void LocalizeShell(ShellLanguage words)
    {
        string Label(string key) => key switch
        {
            "Workspace" => words.Workspace, "Audit" => words.Audit, "History" => words.History, "Providers" => words.Providers,
            "Local models" => words.Models, "Runtime" => words.Runtime, "Audit memory" => words.Memory, "Learning" => words.Learning,
            "Updates" => words.Updates, "Diagnostics" => words.Diagnostics, _ => key,
        };
        static void Set(ContentControl control, string value)
        {
            control.Content = value;
            AdaptiveName(control, value.Replace("_", ""));
        }
#if WINDOWS
        VisualPageTitle.Text = Label(currentPage).Replace("_", "");
        foreach (var item in LogicalDescendants(VisualSidebar).OfType<RadioButton>().ToArray())
            if (item.Tag is string key) Set(item, Label(key));
#else
        VisualPageTitle.Text = Label(pageName);
        foreach (var item in navigation) Set(item.Value, Label(item.Key));
#endif
        LocalizeEventDate();
        Set(VisualPin, words.Save);
        Set(wsSend, words.Send); Set(wsAnalyze, words.Analyze); Set(wsPredict, words.Forecast);
        wsPreferences.Header = words.Settings;
        AdaptiveName(wsPreferences, words.Settings);
        UpdateBrandShell();
    }
}
