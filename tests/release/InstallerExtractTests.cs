using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
namespace DeepSteamInstaller {
 // Unpacks a small package the way the installer does.
 //   all     <package> <folder> <source>: every file is in place, checked and listed in the receipt
 //   damaged <package> <folder> -: contents that differ from the manifest are refused
 //   blocked <package> <folder> -: a file that cannot be moved into place stops the installation
 //   cancel  <package> <folder> -: cancelling halfway leaves no unfinished file
 internal static class InstallerExtractTests {
  static int count;
  static void Check(bool value, string message) { count++; if (!value) throw new Exception(message); }
  static string[] Files(string root) { return Directory.GetFiles(root, "*", SearchOption.AllDirectories); }
  static void NoLeftovers(string root) {
   string[] left = Files(root).Where(file => file.EndsWith(".tmp")).ToArray();
   Check(left.Length == 0, left.Length + " unfinished files left, first: " + left.FirstOrDefault());
  }
  static T Fails<T>(Action action) where T : Exception {
   try { action(); } catch (T error) { return error; }
   throw new Exception("expected " + typeof(T).Name);
  }
  [STAThread] static int Main(string[] args) {
   try {
    AppContext.SetSwitch("Switch.System.IO.UseLegacyPathHandling", false);
    AppContext.SetSwitch("Switch.System.IO.BlockLongPaths", false);
    string mode = args[0], root = Path.GetFullPath(args[2]);
    Package.PackagePath = Path.GetFullPath(args[1]);
    Directory.CreateDirectory(root);
    var percents = new List<int>();
    Action<int> progress = percents.Add;
    if (mode == "all") {
     string kept = Path.Combine(root, "many", "7.txt");
     Directory.CreateDirectory(Path.GetDirectoryName(kept)); File.WriteAllText(kept, "edited by the user");
     string log = null;
     Package.Extract(root, line => log = line, progress, () => false);
     string source = Path.GetFullPath(args[3]);
     string[] names = Files(source).Select(file => file.Substring(source.Length + 1)).ToArray();
     using (SHA256 sha = SHA256.Create())
      foreach (string name in names)
       if (Path.Combine(root, name) != kept)
        Check(sha.ComputeHash(File.ReadAllBytes(Path.Combine(root, name))).SequenceEqual(sha.ComputeHash(File.ReadAllBytes(Path.Combine(source, name)))), "contents of " + name);
     Check(File.ReadAllText(kept) == "edited by the user", "an existing file is preserved");
     Check(log == "Application files are ready: " + names.Length + " files; existing files preserved: 1.", "log: " + log);
     Check(percents.Last() == 100 && percents.SequenceEqual(percents.OrderBy(value => value)), "progress rises to 100");
     string[] receipt = File.ReadAllLines(Path.Combine(root, Package.ExtractReceipt));
     // The manifest does not list itself, and the preserved file was not checked.
     Check(receipt.Length == 1 + names.Length - 2 && receipt.Distinct().Count() == receipt.Length, "receipt lines: " + receipt.Length);
    } else if (mode == "damaged") {
     Fails<InvalidDataException>(() => Package.Extract(root, line => { }, progress, () => false));
     Check(!File.Exists(Path.Combine(root, "many", "201.txt")), "the damaged file is not put in place");
    } else if (mode == "blocked") {
     Directory.CreateDirectory(Path.Combine(root, "many", "200.txt"));
     Fails<IOException>(() => Package.Extract(root, line => { }, progress, () => false));
     Check(!File.Exists(Path.Combine(root, Package.ExtractReceipt)), "no receipt after a failure");
    } else {
     Fails<OperationCanceledException>(() => Package.Extract(root, line => { }, progress, () => Files(root).Length > 150));
     Check(!File.Exists(Path.Combine(root, Package.ExtractReceipt)), "no receipt after cancelling");
    }
    NoLeftovers(root);
    Console.WriteLine("PASS " + count + " assertions");
    return 0;
   } catch (Exception ex) { Console.Error.WriteLine("FAIL " + ex); return 1; }
  }
 }
}
