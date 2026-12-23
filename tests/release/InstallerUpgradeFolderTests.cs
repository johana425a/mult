using System;
using System.IO;
using System.Text;
namespace DeepSteamInstaller {
 // Default folder choice when an older DeepSteam (or leftover files) already sits there.
 internal static class InstallerUpgradeFolderTests {
  static int count;
  static void Check(bool value, string message) { count++; if (!value) throw new Exception(message); }
  static void Marker(string root, string name, string text) {
   Directory.CreateDirectory(root);
   File.WriteAllText(Path.Combine(root, name), text, new UTF8Encoding(false));
  }
  static bool Occupied(string root) { return Directory.Exists(root) && Directory.GetFileSystemEntries(root).Length > 0; }
  [STAThread] static int Main(string[] args) {
   try {
    string top = Path.GetFullPath(args[0]);
    string v = Program.Version;
    Func<string, string> marker = Program.MarkerVersion;
    Func<string, bool> occupied = Occupied;
    Check(Program.ShortVersion("2026.12.21-r11.7") == "r11.7", "short version");
    Check(Program.ShortVersion("2026.10.19-r11.6-settings") == "r11.6-settings", "short version with suffix");
    Check(Program.ShortVersion("2026.12.23-r11.8.1") == "r11.8.1", "short version with three numbers");

    string empty = Path.Combine(top, "empty", "DeepSteam");
    Check(InstallLocation.AvoidOtherInstall(empty, v, marker, occupied) == empty, "missing folder kept");

    string same = Path.Combine(top, "same", "DeepSteam");
    Marker(same, Program.InstalledMarker, "DeepSteam " + v + "\r\n2026-12-22T00:00:00Z");
    Check(Program.MarkerVersion(same) == v, "marker version read");
    Check(InstallLocation.AvoidOtherInstall(same, v, marker, occupied) == same, "same version kept for start/stop");

    string old = Path.Combine(top, "old", "DeepSteam");
    Marker(old, Program.InstalledMarker, "DeepSteam 2026.10.19-r11.6-settings\r\n2026-10-30T00:00:00Z");
    string next = old + "-" + Program.ShortVersion(v);
    Check(InstallLocation.AvoidOtherInstall(old, v, marker, occupied) == next, "older version gets a sibling folder");

    Directory.CreateDirectory(next); File.WriteAllText(Path.Combine(next, "note.txt"), "x");
    Check(InstallLocation.AvoidOtherInstall(old, v, marker, occupied) == next + "-2", "occupied sibling skipped");

    string partial = Path.Combine(top, "partial", "DeepSteam");
    Marker(partial, Program.InstallingMarker, "DeepSteam " + v);
    Check(InstallLocation.AvoidOtherInstall(partial, v, marker, occupied) == partial, "own unfinished install resumes in place");

    string otherPartial = Path.Combine(top, "other-partial", "DeepSteam");
    Marker(otherPartial, Program.InstallingMarker, "DeepSteam 2026.10.19-r11.6-settings");
    Check(InstallLocation.AvoidOtherInstall(otherPartial, v, marker, occupied) != otherPartial, "other version's unfinished install untouched");

    string leftovers = Path.Combine(top, "leftovers", "DeepSteam");
    Directory.CreateDirectory(Path.Combine(leftovers, "data"));
    Check(InstallLocation.AvoidOtherInstall(leftovers, v, marker, occupied) == leftovers + "-" + Program.ShortVersion(v), "leftover files never reused");

    Console.WriteLine("PASS " + count + " assertions");
    return 0;
   } catch (Exception ex) { Console.Error.WriteLine("FAIL " + ex.Message); return 1; }
  }
 }
}
