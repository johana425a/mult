using System;
using System.IO;
namespace DeepSteamInstaller {
 // Reads a built installer layout the way the installer does, before and after Authenticode signing.
 //   check    <package> <expected program copy> <scratch>: payload opens, program copy written exactly
 //   tampered <package> <unused> <scratch>: a changed program copy is refused and nothing is written
 internal static class InstallerSignatureLayoutTests {
  static int count;
  static void Check(bool value, string message) { count++; if (!value) throw new Exception(message); }
  static bool Same(string a, string b) {
   byte[] x = File.ReadAllBytes(a), y = File.ReadAllBytes(b);
   if (x.Length != y.Length) return false;
   for (int i = 0; i < x.Length; i++) if (x[i] != y[i]) return false;
   return true;
  }
  [STAThread] static int Main(string[] args) {
   try {
    string mode = args[0], package = Path.GetFullPath(args[1]), expected = args[2], scratch = Path.GetFullPath(args[3]);
    Directory.CreateDirectory(scratch);
    string launcher = Path.Combine(scratch, "DeepSteam.exe");
    if (mode == "tampered") {
     bool refused = false;
     try { Package.WriteBootstrap(package, launcher); } catch (InvalidDataException) { refused = true; }
     Check(refused, "changed program copy refused");
     Check(!File.Exists(launcher), "nothing written for a changed program copy");
    } else {
     Package.PackagePath = package;
     PayloadSummary summary = Package.Validate();
     Check(summary.Files == 4, "payload files counted: " + summary.Files);
     using (Stream stream = Package.Open()) Check(stream.Length > 4 * 1024 * 1024, "payload segment length");
     Package.WriteBootstrap(package, launcher);
     Check(Same(launcher, Path.GetFullPath(expected)), "installed program equals the program copy");
     string uninstaller = Path.Combine(scratch, "Uninstall-DeepSteam.exe");
     Package.WriteBootstrap(launcher, uninstaller);
     Check(Same(uninstaller, launcher), "small program copied whole");
    }
    Console.WriteLine("PASS " + count + " assertions");
    return 0;
   } catch (Exception ex) { Console.Error.WriteLine("FAIL " + ex); return 1; }
  }
 }
}
