using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
#else
using Avalonia;
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private static readonly string[] EventDateFormats = ["auto", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y%m%d"];
    private static readonly string[] EventDateLabels = ["Auto / ISO", "DD/MM/YYYY", "MM/DD/YYYY", "DD-MM-YYYY", "YYYYMMDD"];
    private readonly Expander wsEventDateOptions = new();
    private TextBlock wsDateColumnLabel = null!, wsDateFormatLabel = null!, wsDateHint = null!, wsDateWarning = null!;
    private JsonObject? wsDateBasis;
    private TextBlock? wsDateEvidence;
    private Button? wsDateReview;

    private sealed record DateWords(string Event, string Column, string Format, string Review, string Chosen,
        string Mapped, string Heading, string Inferred, string Absent, string Hint);

    private DateWords EventDateWords() => VisualCulture.TwoLetterISOLanguageName switch
    {
        "fi" => new("Tapahtumapäivä", "Päivämääräsarake", "Päivämäärän muoto", "Tarkista päivämäärävalinta",
            "Oma valinta", "Sarakerooli", "Otsikosta", "Päätelty", "Ei päivämääräsaraketta",
            "Jos päivämääriä on useita, kirjoita haluamasi sarakkeen tarkka otsikko. Valitse muoto ja suorita laskenta uudelleen."),
        "fr" => new("Date de l’événement", "Colonne de date", "Format de date", "Revoir la date choisie",
            "Choix explicite", "Rôle attribué", "En-tête", "Déduction", "Aucune colonne de date",
            "En présence de plusieurs dates, saisissez l’en-tête exact de la colonne à utiliser. Choisissez son format et relancez le calcul."),
        "de" => new("Ereignisdatum", "Datumsspalte", "Datumsformat", "Datumsauswahl prüfen",
            "Eigene Auswahl", "Zugeordnete Rolle", "Spaltenüberschrift", "Abgeleitet", "Keine Datumsspalte",
            "Bei mehreren Datumsangaben die genaue Spaltenüberschrift eingeben. Format wählen und Berechnung erneut starten."),
        "es" => new("Fecha del evento", "Columna de fecha", "Formato de fecha", "Revisar la fecha elegida",
            "Selección explícita", "Función asignada", "Encabezado", "Deducción", "Sin columna de fecha",
            "Si hay varias fechas, escribe el encabezado exacto de la columna que quieres usar. Elige el formato y repite el cálculo."),
        "ar" => new("تاريخ الحدث", "عمود التاريخ", "تنسيق التاريخ", "مراجعة اختيار التاريخ",
            "اختيار صريح", "دور محدد", "عنوان العمود", "مستنتج", "لا يوجد عمود تاريخ",
            "عند وجود عدة تواريخ، أدخل عنوان العمود المطلوب بدقة. اختر تنسيق التاريخ ثم أعد الحساب."),
        "hi" => new("घटना की तारीख", "तारीख का कॉलम", "तारीख का प्रारूप", "तारीख का चयन जाँचें",
            "आपका चयन", "निर्धारित भूमिका", "कॉलम का शीर्षक", "अनुमानित", "तारीख का कॉलम नहीं है",
            "कई तारीखें हों तो इच्छित कॉलम का सटीक शीर्षक लिखें। प्रारूप चुनें और गणना फिर से चलाएँ।"),
        "ja" => new("イベント日", "日付列", "日付形式", "日付の選択を確認",
            "ユーザー指定", "役割の指定", "列見出し", "推定", "日付列なし",
            "日付が複数ある場合は、使用する列の見出しを正確に入力してください。形式を選択し、再計算してください。"),
        _ => new("Event date", "Date column", "Date format", "Review date selection",
            "Your selection", "Mapped role", "From heading", "Inferred", "No date column",
            "For multiple dates, enter the exact heading of the event to use. Choose its format and run the calculation again.")
    };

    private void BuildEventDateFields(Panel composer)
    {
        var panel = new StackPanel();
        composer.Children.Add(wsEventDateOptions);
        wsEventDateOptions.Content = panel;
        wsDateWarning = WsLabel(panel, "", 15);
        WsVisible(wsDateWarning, false);
        var row = WsRow(panel);
        wsDateColumnLabel = WsField(row, "Date column", wsDateColumn, 275);
        wsDateFormatLabel = WsField(row, "Date format", wsDateFormat, 182);
        wsDateHint = WsLabel(panel, "");
        LocalizeEventDate();
    }

    private void RevealEventDateFields()
    {
        WsVisible(wsTools, true);
        wsTools.IsExpanded = true;
        wsEventDateOptions.IsExpanded = true;
        wsDateColumn.Focus();
        wsEventDateOptions.BringIntoView();
    }

    private void ShowEventDateBasis(Panel card, JsonObject analytics)
    {
        // Keep the accepted event and format separate from editable inputs, even after a theme or locale change.
        wsDateEvidence = WsLabel(card, "", 16);
        wsDateBasis = analytics["date_basis"] as JsonObject;
        wsDateReview = WsButton(WsRow(card), "", () => { RevealEventDateFields(); return Task.CompletedTask; });
        LocalizeEventDate();
    }

    private void LocalizeEventDate()
    {
        if (wsDateHint is null) return;
        var words = EventDateWords();
        wsEventDateOptions.Header = words.Event;
        AdaptiveName(wsEventDateOptions, words.Event);
        AdaptiveName(wsDateColumn, wsDateColumnLabel.Text = words.Column);
        AdaptiveName(wsDateFormat, wsDateFormatLabel.Text = words.Format);
        wsDateHint.Text = words.Hint;
        if (wsDateEvidence is null || wsDateReview is null) return;
        wsDateReview.Content = words.Review;
        AdaptiveName(wsDateReview, words.Review);
        var basis = wsDateBasis;
        var field = basis.Text("column");
        string source = basis.Text("selection") switch
        {
            "date_column" => words.Chosen, "role" => words.Mapped,
            "header" => words.Heading, "inferred" => words.Inferred, _ => "—"
        };
        var pattern = basis.Text("format");
        int index = Array.IndexOf(EventDateFormats, pattern);
        string display = index < 0 ? pattern : EventDateLabels[index];
        wsDateEvidence.Text = field.Length == 0 ? words.Absent :
            $"{words.Event}   ·   {field}   ·   {source}   ·   {words.Format}   {display}";
        AdaptiveName(wsDateEvidence, wsDateEvidence.Text);
    }
}
