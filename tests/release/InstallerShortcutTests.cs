using System;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
namespace DeepSteamInstaller {
 internal static class InstallerShortcutTests {
  static void Check(bool value, string message) { if (!value) throw new Exception(message); }
  // Same Unicode-safe writer as the installer, so names in any script work.
  static void Link(string file, string target, string arguments) { ShellLink.Save(file, target, arguments, Path.GetDirectoryName(target), "", null); }
  [STAThread] static int Main(string[] args) {
   try {
    AppContext.SetSwitch("Switch.System.IO.UseLegacyPathHandling", false);
    AppContext.SetSwitch("Switch.System.IO.BlockLongPaths", false);
    string root = Path.GetFullPath(args[0]);
    string desktop = Path.Combine(root, "isolated desktop"); Directory.CreateDirectory(desktop);
    string programs = Path.Combine(root, "isolated programs"); Directory.CreateDirectory(programs);
    var context = new UninstallContext { Root=Path.Combine(root, "owned app"), Id=Guid.NewGuid().ToString("N") };
    string launcher=Path.Combine(context.Root, "DeepSteam.exe");
    var ownedNames=new System.Collections.Generic.List<string>{"DeepSteam.lnk", "Stop DeepSteam.lnk", "\u5173\u95ed DeepSteam.lnk"};
    foreach(string language in SetupText.Languages) { SetupText.Use(language); string name=InstallerForm.ShortcutFileName(SetupText.T("shortcut.stopName")); if(!ownedNames.Contains(name)) ownedNames.Add(name); }
    SetupText.Use("en");
    string[] owned=ownedNames.ToArray();
    foreach(string name in owned) Link(Path.Combine(desktop,name),launcher,name=="DeepSteam.lnk"?"--launch":"--stop");
    string other=Path.Combine(desktop,"\u5173\u95ed DeepSteam other.lnk");
    Link(other,Path.Combine(root,"another app","DeepSteam.exe"),"--stop");
    string wrong=Path.Combine(desktop,"DeepSteam user action.lnk"); Link(wrong,launcher,"--unrelated");
    string menu=Path.Combine(programs,"DeepSteam-"+context.Id.Substring(0,8)); Directory.CreateDirectory(menu);
    string uninstall=Path.Combine(menu,"Uninstall DeepSteam.lnk");
    Link(uninstall,Path.Combine(context.Root,"Uninstall-DeepSteam.exe"),"");
    UninstallCore.RemoveShortcuts(context,desktop,programs);
    foreach(string name in owned) Check(!File.Exists(Path.Combine(desktop,name)),"Owned shortcut retained: "+name);
    Check(!File.Exists(uninstall),"Uninstall shortcut retained");
    Check(!Directory.Exists(menu),"Empty owned menu retained");
    Check(File.Exists(other),"Another installation shortcut removed");
    Check(File.Exists(wrong),"Unrelated user action removed");
    // The folder of the installation in scripts that no single code page holds together.
    string named=Path.Combine(root,"\u5b66\u4e60 \u30d7\u30ed\u30b0\u30e9\u30e0 Jos\u00e9 \ud55c\uae00"), number=Guid.NewGuid().ToString("N");
    string menus=Path.Combine(named,"programs"); Directory.CreateDirectory(menus);
    File.WriteAllText(Path.Combine(named,UninstallRegistration.IdName),number);
    for(int time=0;time<2;time++) UninstallRegistration.CreateUninstallShortcut(named,menus);
    string target,arguments;
    ShellLink.Read(Path.Combine(menus,"DeepSteam-"+number.Substring(0,8),"Uninstall DeepSteam.lnk"),out target,out arguments);
    Check(target==Path.Combine(named,"Uninstall-DeepSteam.exe")&&arguments=="","The uninstall entry does not lead to its program: "+target);
    Console.WriteLine("PASS "+(owned.Length+5)+" assertions ("+owned.Length+" owned names, every display language); actual COM shortcuts in isolated folders; no desktop operations"); return 0;
   } catch(Exception error) { Console.Error.WriteLine(error); return 1; }
  }
 }
}
