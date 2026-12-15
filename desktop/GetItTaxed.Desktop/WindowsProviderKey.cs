using System.IO;
using System.Security;
using System.Security.Cryptography;
using System.Text.Json;

namespace GetItTaxed.Desktop;

// Explicit, short-lived display on the signed-in user's PC only. The settings
// RPC, diagnostics, clipboard and engine event stream never return a key.
internal static class WindowsProviderKey
{
    internal static SecureString Read(string dataDirectory, string profileId)
    {
        const string failure = "Windows could not open this saved key. You can replace it with a new one.";
        byte[]? plain = null;
        try
        {
            if (string.IsNullOrWhiteSpace(profileId)) throw new InvalidOperationException(failure);
            var file = new FileInfo(Path.Combine(dataDirectory, "credentials.dpapi"));
            if ((file.Attributes & FileAttributes.ReparsePoint) != 0) throw new InvalidOperationException(failure);
            plain = ProtectedData.Unprotect(File.ReadAllBytes(file.FullName), null, DataProtectionScope.CurrentUser);
            var reader = new Utf8JsonReader(plain);
            if (!reader.Read() || reader.TokenType != JsonTokenType.StartObject) throw new InvalidOperationException(failure);
            while (reader.Read() && reader.TokenType == JsonTokenType.PropertyName)
            {
                bool match = reader.ValueTextEquals(profileId);
                if (!reader.Read() || reader.TokenType != JsonTokenType.String) break;
                if (!match) continue;
                char[] buffer = new char[reader.ValueSpan.Length];
                var secret = new SecureString();
                try
                {
                    int count = reader.CopyString(buffer);
                    if (count == 0) throw new InvalidOperationException(failure);
                    for (int i = 0; i < count; ++i) secret.AppendChar(buffer[i]);
                    secret.MakeReadOnly();
                    return secret;
                }
                catch { secret.Dispose(); throw; }
                finally { Array.Clear(buffer); }
            }
        }
        catch (Exception ex) when (ex is IOException or CryptographicException or JsonException or
            UnauthorizedAccessException or ArgumentException or InvalidOperationException or SecurityException)
        {
            throw new InvalidOperationException(failure);
        }
        finally { if (plain != null) CryptographicOperations.ZeroMemory(plain); }
        throw new InvalidOperationException(failure);
    }
}
