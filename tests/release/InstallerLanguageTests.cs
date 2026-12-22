using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text.RegularExpressions;
namespace DeepSteamInstaller {
 // Language choice and wording of the installer and uninstaller. No window,
 // registry, shortcut or file outside the given folder is touched.
 internal static class InstallerLanguageTests {
  static int checks;
  static void Check(bool ok, string message) { checks++; if (!ok) throw new Exception(message); }
  [STAThread] static int Main(string[] args) {
   try {
    string[] codes = SetupText.Languages;
    Check(codes.Length >= 12 && codes[0] == "en", "English must come first and every app language must be present");
    var cases = new Dictionary<string, string> {
     {"en-US","en"},{"en-GB","en"},{"zh-CN","zh"},{"zh-Hans","zh"},{"zh-SG","zh"},{"zh-TW","zh-TW"},{"zh-HK","zh-TW"},{"zh-MO","zh-TW"},{"zh-Hant-TW","zh-TW"},
     {"ja-JP","ja"},{"ko-KR","ko"},{"de-DE","de"},{"de-AT","de"},{"fr-FR","fr"},{"fr-CA","fr"},{"es-MX","es"},{"es-ES","es"},{"pt-BR","pt"},{"pt-PT","pt"},
     {"ru-RU","ru"},{"vi-VN","vi"},{"ar-SA","ar"},{"ar-EG","ar"},{"it-IT","en"},{"nl-NL","en"},{"th-TH","en"}};
    foreach (var item in cases) {
     CultureInfo culture = null;
     try { culture = new CultureInfo(item.Key); } catch (CultureNotFoundException) { continue; }
     Check(SetupText.Detect(null, culture) == item.Value, "Windows language " + item.Key + " should use " + item.Value + ", got " + SetupText.Detect(null, culture));
    }
    Check(SetupText.Detect("ja", new CultureInfo("de-DE")) == "ja", "DEEPSTEAM_LANGUAGE must win over the Windows language");
    Check(SetupText.Detect("xx", new CultureInfo("de-DE")) == "de", "An unknown override must fall back to the Windows language");
    Check(SetupText.Detect("", CultureInfo.InvariantCulture) == "en", "English is the fallback");
    var english = new Dictionary<string, string>();
    SetupText.Use("en");
    string source = File.ReadAllText(args[0]);
    var keys = new HashSet<string>();
    foreach (Match m in Regex.Matches(source, "SetupText\\.[TF]\\(\"([^\"]+)\"")) keys.Add(m.Groups[1].Value);
    foreach (Match m in Regex.Matches(source, "SetupText\\.All\\(\"([^\"]+)\"")) keys.Add(m.Groups[1].Value);
    Check(keys.Count > 150, "Installer source keys not found");
    foreach (string key in keys) { english[key] = SetupText.T(key); Check(english[key] != key, "Missing English text: " + key); }
    var sameAsEnglishAllowed = new HashSet<string> { "sep.sentence", "sep.item" };
    foreach (string code in codes) {
     SetupText.Use(code);
     Check(SetupText.Language == code, "Cannot select " + code);
     int translated = 0;
     foreach (string key in keys) {
      string text = SetupText.T(key);
      Check(text != key, code + " has no text for " + key);
      Check(code == "zh" || code == "zh-TW" || code == "ja" || !Regex.IsMatch(text, "[\u4e00-\u9fff]"), code + " shows Chinese characters for " + key);
      int placeholders = Regex.Matches(english[key], "\\{\\d\\}").Count;
      object[] values = new object[placeholders];
      for (int i = 0; i < placeholders; i++) values[i] = "<" + i + ">";
      string formatted = SetupText.F(key, values);
      for (int i = 0; i < placeholders; i++) Check(formatted.Contains("<" + i + ">"), code + " drops {" + i + "} in " + key);
      if (text != english[key]) translated++;
     }
     Check(code == "en" || translated > keys.Count * 9 / 10, code + " looks untranslated");
     string shortcut = InstallerForm.ShortcutFileName(SetupText.T("shortcut.stopName"));
     Check(shortcut.EndsWith(".lnk") && shortcut.IndexOfAny(Path.GetInvalidFileNameChars()) < 0, code + " stop shortcut name is not a valid file name");
     Check(SetupText.RightToLeft == (code == "ar"), code + " text direction");
     Check(!String.IsNullOrEmpty(SetupText.FontName), code + " font");
    }
    var stopNames = new List<string>(SetupText.All("shortcut.stopName"));
    Check(stopNames.Contains("Stop DeepSteam") && stopNames.Contains("\u5173\u95ed DeepSteam"), "Uninstall must recognise English and Chinese stop shortcuts");
    Console.WriteLine("PASS " + checks + " assertions; " + codes.Length + " languages; " + keys.Count + " strings; no window or system change");
    return 0;
   } catch (Exception error) { Console.Error.WriteLine(error); return 1; }
  }
 }
}
