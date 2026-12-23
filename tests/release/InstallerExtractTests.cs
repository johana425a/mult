using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Threading;
namespace DeepSteamInstaller {
 // Unpacks a small package the way the installer does.
 //   all     <package> <folder> <source>: every file is in place, checked and listed in the receipt
 //   damaged <package> <folder> -: contents that differ from the manifest are refused
 //   blocked <package> <folder> -: a file that cannot be moved into place stops the installation
 //   held    <package> <folder> -: a file that a virus scanner has open for a moment does not
 //   line    <package> <folder> -: files that are held do not stop the others, nor cancelling
 //   cancel  <package> <folder> -: cancelling halfway leaves no unfinished file
 //   cut     <package> <folder> <text key>: a download that broke off is named as such
 //   copy    <package> <folder> <source>: the same as "all", through the small copy in the package
 //   copy-unusable <package> <folder> <source>: the same again when that copy cannot be started
 //   copy-damaged, copy-cancel <package> <folder> -: the copy's failure and cancellation arrive here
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
  // A closed temporary file of the installer; a scanner has it open when `held`: others may read
  // and write it, but not move or delete it.
  static UnpackedFile Unpacked(string folder, string name, List<FileStream> held, List<string> placed) {
   string temporary = Path.Combine(folder, name + ".tmp");
   FileStream output = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.ReadWrite);
   output.WriteByte(1);
   if (held != null) held.Add(new FileStream(temporary, FileMode.Open, FileAccess.Read, FileShare.ReadWrite));
   return new UnpackedFile(name, output, temporary, Path.Combine(folder, name), () => { lock (placed) placed.Add(name); });
  }
  static void LetGo(List<FileStream> held) { foreach (FileStream file in held) file.Dispose(); held.Clear(); }
  static string[] Copies() {
   return Directory.GetDirectories(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Temp"), "DeepSteam-Setup-*");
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
    string[] copies = mode.StartsWith("copy") ? Copies() : null;
    if (mode == "all" || mode == "copy" || mode == "copy-unusable") {
     string kept = Path.Combine(root, "many", "7.txt");
     Directory.CreateDirectory(Path.GetDirectoryName(kept)); File.WriteAllText(kept, "edited by the user");
     var logs = new List<string>();
     if (mode == "all") Package.Extract(root, logs.Add, progress, () => false);
     else Package.Unpack(root, logs.Add, progress, () => false);
     Check(logs.Any(line => line.StartsWith("Unpacking in the installer itself: ")) == (mode == "copy-unusable"), "who unpacked: " + logs[0]);
     string log = logs.Last();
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
    } else if (mode == "copy-damaged") {
     IOException error = Fails<IOException>(() => Package.Unpack(root, line => { }, progress, () => false));
     Check(error.Message == SetupText.T("err.packageIntegrity"), "message: " + error.Message);
     Check(!File.Exists(Path.Combine(root, "many", "201.txt")), "the damaged file is not put in place");
    } else if (mode == "copy-cancel") {
     Fails<OperationCanceledException>(() => Package.Unpack(root, line => { }, progress, () => true));
     Check(!File.Exists(Path.Combine(root, Package.ExtractReceipt)), "no receipt after cancelling");
    } else if (mode.StartsWith("cut")) {
     InvalidDataException error = Fails<InvalidDataException>(() => Package.Unpack(root, line => { }, progress, () => false));
     Check(error.Message == SetupText.T(args[3]), "message: " + error.Message);
     Check(Files(root).Length == 0, "nothing is unpacked");
    } else if (mode == "blocked") {
     Directory.CreateDirectory(Path.Combine(root, "many", "200.txt"));
     Fails<IOException>(() => Package.Extract(root, line => { }, progress, () => false));
     Check(!File.Exists(Path.Combine(root, Package.ExtractReceipt)), "no receipt after a failure");
    } else if (mode == "held") {
     string written = Path.Combine(root, "new.part"), placed = Path.Combine(root, "placed.txt");
     File.WriteAllText(written, "new");
     // As a scanner opens it: others may read and write, but not move or delete.
     Action<string, Action> whileScanned = (file, action) => {
      using (var opened = new ManualResetEvent(false)) {
       var scanner = new Thread(() => {
        using (new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite)) { opened.Set(); Thread.Sleep(400); }
       });
       scanner.Start(); opened.WaitOne();
       Fails<IOException>(action);
       Package.WhenFree(action);
       scanner.Join();
      }
     };
     whileScanned(written, () => File.Move(written, placed));
     Check(File.ReadAllText(placed) == "new" && !File.Exists(written), "the file is moved when it is free");
     whileScanned(placed, () => File.Delete(placed));
     Check(!File.Exists(placed), "the file is deleted when it is free");
     File.WriteAllText(written, "new"); File.WriteAllText(placed, "old");
     var clock = System.Diagnostics.Stopwatch.StartNew();
     Fails<IOException>(() => Package.WhenFree(() => File.Move(written, placed)));
     Check(clock.ElapsedMilliseconds < 5000 && File.ReadAllText(placed) == "old", "what waiting cannot change is reported at once");
    } else if (mode == "line") {
     var held = new List<FileStream>(); var placed = new List<string>();
     // More files than there are threads: one that waits must not keep a thread from the others.
     using (var finisher = new FileFinisher()) {
      for (int i = 0; i < 20; i++) finisher.Add(Unpacked(root, "held-" + i, held, placed));
      for (int i = 0; i < 200; i++) finisher.Add(Unpacked(root, "free-" + i, null, placed));
      int asked = 0;
      finisher.Complete(() => {
       lock (placed) if (placed.Count < 200) return;
       if (asked++ == 0) Check(placed.All(name => name.StartsWith("free-")), "the held files are not in place yet");
       LetGo(held);
      });
      Check(asked > 0 && placed.Distinct().Count() == 220 && Files(root).Length == 220, "every file is in place: " + placed.Count);
     }
     // Cancelled while files are held: they are removed as soon as the scanner lets go.
     string cancelled = Directory.CreateDirectory(Path.Combine(root, "cancelled")).FullName;
     placed.Clear();
     Fails<OperationCanceledException>(() => {
      using (var finisher = new FileFinisher()) {
       for (int i = 0; i < 20; i++) finisher.Add(Unpacked(cancelled, "held-" + i, held, placed));
       finisher.Complete(() => { new Thread(() => { Thread.Sleep(600); LetGo(held); }).Start(); throw new OperationCanceledException(); });
      }
     });
     Check(Files(cancelled).Length == 0 && placed.Count == 0, "nothing is left after cancelling");
     // A program that never lets go ends the installation with its reason, and the rest is removed.
     string stays = Directory.CreateDirectory(Path.Combine(root, "stays")).FullName;
     FileFinisher.LongestHold = 500; FileFinisher.LongestCleaning = 500;
     IOException reason = Fails<IOException>(() => {
      using (var finisher = new FileFinisher()) { finisher.Add(Unpacked(stays, "GUIDE.md", held, placed)); finisher.Complete(() => { }); }
     });
     Check(reason.Message == SetupText.F("err.fileHeld", "GUIDE.md"), "message: " + reason.Message);
     LetGo(held); File.Delete(Path.Combine(stays, "GUIDE.md.tmp"));
     // What waiting cannot change is still reported at once.
     Directory.CreateDirectory(Path.Combine(stays, "folder"));
     FileFinisher.LongestHold = 60000;
     Fails<IOException>(() => { using (var finisher = new FileFinisher()) { finisher.Add(Unpacked(stays, "folder", null, placed)); finisher.Complete(() => { }); } });
    } else {
     Fails<OperationCanceledException>(() => Package.Extract(root, line => { }, progress, () => Files(root).Length > 150));
     Check(!File.Exists(Path.Combine(root, Package.ExtractReceipt)), "no receipt after cancelling");
    }
    NoLeftovers(root);
    if (copies != null) Check(!Copies().Except(copies).Any(), "the copy is removed");
    Console.WriteLine("PASS " + count + " assertions");
    return 0;
   } catch (Exception ex) { Console.Error.WriteLine("FAIL " + ex); return 1; }
  }
 }
}
