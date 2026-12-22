using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Security.Cryptography;
using System.Windows.Forms;
using Microsoft.Win32;
namespace DeepSteamInstaller {
 internal static class InstallerPresentationTests {
  static int checks;
  static void Check(bool ok,string message) { checks++; if(!ok) throw new Exception(message); }
  static void Own(UninstallContext context,string name,string value) {
   string file=Path.Combine(context.Root,name); File.WriteAllText(file,value);
   context.Files.Add(new UninstallFile{Path=name,Bytes=new FileInfo(file).Length,Hash=UninstallRegistration.Sha(file)});
  }
  // Paints one 30 fps frame of the working mark and returns the square around its centre.
  static Bitmap MarkFrame(SetupHero hero,MethodInfo paint,int frame) {
   hero.Phase=frame/30.0;
   using(var canvas=new Bitmap(1240,280)) {
    canvas.SetResolution(192,192);
    using(Graphics g=Graphics.FromImage(canvas)) {
     g.Clear(SetupTheme.Paper);
     paint.Invoke(hero,new object[]{new PaintEventArgs(g,new Rectangle(0,0,1240,280))});
    }
    return canvas.Clone(new Rectangle(1240-184-120,128-120,240,240),canvas.PixelFormat);
   }
  }
  // Mean channel difference over the dots, leaving out the pulsing centre.
  static double MarkDifference(Bitmap a,Bitmap b) {
   double sum=0; int count=0;
   for(int y=0;y<240;y++) for(int x=0;x<240;x++) {
    double r=Math.Sqrt((x-120.0)*(x-120.0)+(y-120.0)*(y-120.0));
    if(r<40||r>118) continue;
    Color p=a.GetPixel(x,y),q=b.GetPixel(x,y);
    sum+=Math.Abs(p.R-q.R)+Math.Abs(p.G-q.G)+Math.Abs(p.B-q.B); count+=3;
   }
   return sum/count;
  }
  // While setup works the mark must turn as one rigid field: a quarter turn
  // (2 s at 45 degrees per second) later it is the same picture, rotated. Any
  // change of the dot pattern itself, such as dots joining into arms, fails.
  static void CheckMarkTurnsRigidly() {
   typeof(SetupTheme).GetField("motionEnabled",BindingFlags.Static|BindingFlags.NonPublic).SetValue(null,true);
   if(!SetupTheme.Motion) { Console.WriteLine("NOT RUN mark rotation: high contrast is on"); return; }
   MethodInfo paint=typeof(SetupHero).GetMethod("OnPaint",BindingFlags.Instance|BindingFlags.NonPublic);
   using(var hero=new SetupHero{Width=1240,Height=280,Busy=true,Progress=0.5}) {
    for(int frame=0;frame<240;frame++) MarkFrame(hero,paint,frame).Dispose();
    Bitmap previous=MarkFrame(hero,paint,240);
    for(int quarter=1;quarter<=4;quarter++) {
     for(int frame=1;frame<60;frame++) MarkFrame(hero,paint,180+quarter*60+frame).Dispose();
     Bitmap next=MarkFrame(hero,paint,240+quarter*60);
     double still=MarkDifference(previous,next);
     previous.RotateFlip(RotateFlipType.Rotate90FlipNone);
     double turned=MarkDifference(previous,next);
     Check(still>4,"The working mark does not turn: "+still);
     Check(turned<still/3,"The dots changed their pattern instead of turning: "+turned+" against "+still);
     previous.Dispose(); previous=next;
    }
    previous.Dispose();
   }
  }
  static object Field(object instance,string name) {
   return instance.GetType().GetField(name,BindingFlags.Instance|BindingFlags.NonPublic).GetValue(instance);
  }
  static double RimBrightness(Bitmap image) {
   double sum=0; int count=0;
   for(int y=0;y<240;y++) for(int x=0;x<240;x++) {
    double r=Math.Sqrt((x-120.0)*(x-120.0)+(y-120.0)*(y-120.0));
    if(r<85||r>105) continue;
    sum+=image.GetPixel(x,y).R-SetupTheme.Paper.R; count++;
   }
   return sum/count;
  }
  // The uninstall mark follows items really removed: whole during the checks,
  // smaller with every removed share, dark at the end and whole again on a retry.
  static void CheckUninstallMark() {
   MethodInfo paint=typeof(SetupHero).GetMethod("OnPaint",BindingFlags.Instance|BindingFlags.NonPublic);
   var context=new UninstallContext{Root=@"D:\DeepSteam",Version="fixture",Id="fixture"};
   foreach(string language in SetupText.Languages) {
    SetupText.Use(language);
    using(var form=new UninstallForm(context,true)) {
     form.PerformLayout();
     Check((bool)Field(form,"markShown"),"The mark does not fit the default uninstall window in "+language);
     Check(!form.Visible,"Tests must never show a native window");
    }
   }
   SetupText.Use("en");
   using(var form=new UninstallForm(context,true)) {
    var hero=(SetupHero)Field(form,"hero");
    form.ResetProgress(1);
    form.ApplyProgress(new UninstallProgress{RunId=1,Phase="check",Message="fixture",Completed=80,Total=100});
    Check(hero.Progress==1,"Checking files must not put dots out");
    form.ApplyProgress(new UninstallProgress{RunId=1,Phase="remove",Message="fixture",Completed=30,Total=100});
    Check(Math.Abs(hero.Progress-0.7)<1e-9,"Dots must follow the removed share");
    form.ApplyProgress(new UninstallProgress{RunId=1,Phase="remove",Message="fixture",Completed=20,Total=100});
    Check(Math.Abs(hero.Progress-0.7)<1e-9,"Dots must not light up again within one run");
    form.FinishProgress(false,"fixture");
    Check(Math.Abs(hero.Progress-0.7)<1e-9,"A failed run must not look complete");
    form.ResetProgress(2); Check(hero.Progress==1,"A retry starts with the whole mark");
    form.FinishProgress(true,"fixture"); Check(hero.Progress==0,"A finished uninstall leaves only the centre");
   }
   using(var hero=new SetupHero{Width=1240,Height=280,Draining=true,Progress=1}) {
    double whole; using(Bitmap image=MarkFrame(hero,paint,90)) whole=RimBrightness(image);
    hero.Progress=0.5; for(int frame=91;frame<240;frame++) MarkFrame(hero,paint,frame).Dispose();
    double half; using(Bitmap image=MarkFrame(hero,paint,240)) half=RimBrightness(image);
    Check(half<whole*0.6,"The rim must go dark first: "+half+" against "+whole);
    Check(hero.Settled,"The uninstall mark must settle so that its timer can stop");
   }
  }
  [STAThread] static int Main(string[] args) {
   try {
    AppContext.SetSwitch("Switch.System.IO.UseLegacyPathHandling",false);
    AppContext.SetSwitch("Switch.System.IO.BlockLongPaths",false);
    string root=Path.GetFullPath(args[0]); Directory.CreateDirectory(root);
    Check(SetupTheme.Paper.ToArgb()==ColorTranslator.FromHtml("#1c1814").ToArgb(),"Background must match app dark palette");
    Check(SetupTheme.Accent.ToArgb()==ColorTranslator.FromHtml("#d97a48").ToArgb(),"Accent must match app dark palette");
    CheckMarkTurnsRigidly(); CheckUninstallMark();
    string reason="The installation directory does not match the Windows registration. No files were deleted.";
    SetupText.Use("zh");
    Check(Uninstaller.FailureMessage(reason).Contains("\u767b\u8bb0\u4e0d\u4e00\u81f4"),"Chinese explanation lost");
    SetupText.Use("en");
    Check(Uninstaller.FailureMessage(reason).Contains("No files were deleted."),"English explanation lost");
    foreach(string language in SetupText.Languages)
    foreach(float scale in new[]{1F,1.5F,2F}) {
     SetupText.Use(language);
     string text=Uninstaller.FailureMessage(reason);
     Check(text!=reason && text.Length>0,"Explanation missing in "+language);
     using(var dialog=new SetupDialog(text,SetupText.T("uninstall.notFinishedTitle"),false)) {
      dialog.Scale(new SizeF(scale,scale)); dialog.PerformLayout();
      foreach(Control control in dialog.Controls) control.PerformLayout();
      dialog.BodyViewport.PerformLayout();
      Check(!dialog.Visible,"Tests must never show a native window");
      Check(dialog.Body.Width<=dialog.BodyViewport.ClientSize.Width,"Message exceeds available width at "+scale+" in "+language);
      Check(dialog.Body.Height<=dialog.BodyViewport.ClientSize.Height,"Short error clipped at "+scale+" in "+language);
      Check((dialog.RightToLeft==RightToLeft.Yes)==(language=="ar"),"Text direction wrong in "+language);
      Check(dialog.Heading.MaximumSize.Width>0,"Heading must wrap");
      Check(dialog.MaximizeBox,"Long diagnostics must allow maximize");
     }
    }
    SetupText.Use("zh");
    string journalFixture=Path.Combine(root,"journal-size-fixture.json");
    byte[] snapshot=new byte[]{1,2,3}; string snapshotName=UninstallRegistration.ManifestName;
    string savedName=UninstallUpgrade.WriteJournalSnapshot(journalFixture,snapshotName,snapshot);
    string snapshotFile=Path.Combine(journalFixture+".snapshots",snapshotName);
    var snapshotRow=new Dictionary<string,object>{{"path",snapshotName},{"before_file",savedName},{"before_sha",UninstallRegistration.Sha(snapshotFile)}};
    Check(Convert.ToBase64String(UninstallUpgrade.ReadJournalSnapshot(journalFixture,snapshotRow))=="AQID","External snapshot roundtrip failed");
    bool snapshotRejected=false;
    try { UninstallUpgrade.WriteJournalSnapshot(journalFixture,"../outside",snapshot); } catch(IOException) { snapshotRejected=true; }
    Check(snapshotRejected,"Snapshot escaped its transaction directory");
    File.WriteAllBytes(snapshotFile,new byte[]{4,5,6}); snapshotRejected=false;
    try { UninstallUpgrade.ReadJournalSnapshot(journalFixture,snapshotRow); } catch(IOException) { snapshotRejected=true; }
    Check(snapshotRejected,"Tampered rollback bytes were accepted");
    snapshotRow.Remove("before_file"); snapshotRow["before"]="AQID";
    Check(Convert.ToBase64String(UninstallUpgrade.ReadJournalSnapshot(journalFixture,snapshotRow))=="AQID","Legacy ownership journal cannot be recovered");
    string phase; int percent;
    Check(InstallProgress.TryParse("Integrity: 50/200",out phase,out percent)&&percent==25&&phase==SetupText.T("phase.verifyingFiles"),"Measured verification progress");
    Check(InstallProgress.TryParse("Runtime: 6/12",out phase,out percent)&&percent==50,"Measured runtime progress");
    foreach(string invalid in new[]{"Integrity: 0/0","Runtime: 13/12","Runtime: -1/12","arbitrary 3/10"})
     Check(!InstallProgress.TryParse(invalid,out phase,out percent),"Invalid progress accepted");
    byte[] payload=new byte[3500000]; for(int i=0;i<payload.Length;i++) payload[i]=(byte)(i%251);
    var observed=new List<int>(); byte[] expected;
    using(var sha=SHA256.Create()) expected=sha.ComputeHash(payload);
    using(var input=new MemoryStream(payload)) {
     byte[] actual=Package.HashWithProgress(input,delegate(int p){observed.Add(p);});
     Check(Convert.ToBase64String(actual)==Convert.ToBase64String(expected),"Progress must preserve payload SHA256");
    }
    Check(observed.Count>1 && observed[observed.Count-1]==100,"Hashing must report real completion");
    for(int i=1;i<observed.Count;i++) Check(observed[i]>=observed[i-1],"Hash progress moved backwards");
    string exe=Path.Combine(root,"Uninstall-DeepSteam.exe");
    Check(Uninstaller.ResolveRoot(new string[0],exe)==root,"Installed entry resolves incorrectly");
    Check(Uninstaller.ResolveRoot(new[]{"--uninstall-from-desktop",root},exe)==root,"Desktop entry root lost");
    Check(Uninstaller.ResolveRoot(new[]{"--uninstall-worker",root,"fixture-id"},Path.Combine(root,"temp","Uninstall-DeepSteam.exe"))==root,"Worker forgot original root");
    bool rejected=false;
    try { Uninstaller.ResolveRoot(new[]{"--uninstall-from-desktop",Path.Combine(root,"wrong")},exe); } catch(IOException) { rejected=true; }
    Check(rejected,"Wrong desktop root must never be authorized");
    var context=new UninstallContext{Root=root,Id=Guid.NewGuid().ToString("N"),Version="fixture",Manifest=Path.Combine(root,UninstallRegistration.ManifestName)};
    context.DataRoots.Add(root);
    try {
     Own(context,Program.InstalledMarker,"DeepSteam fixture\r\nfixture timestamp");
     Own(context,"Uninstall-DeepSteam.exe","fixture file");
     UninstallRegistration.Write(context);
     Check(UninstallRegistration.Verify(root).Id==context.Id,"Correctly registered desktop root rejected");
     using(var key=Registry.CurrentUser.OpenSubKey(UninstallRegistration.RegistryName(context.Id),true)) key.SetValue("InstallLocation",Path.Combine(root,"wrong"));
     rejected=false;
     try { UninstallRegistration.Verify(root); } catch(IOException e) { rejected=e.Message==reason; }
     Check(rejected,"Moved/unregistered root must still block removal");
     Check(File.Exists(exe)&&File.Exists(context.Manifest),"Read-only failure deleted files");
    } finally { Registry.CurrentUser.DeleteSubKeyTree(UninstallRegistration.RegistryName(context.Id),false); }
    Console.WriteLine("PASS "+checks+" assertions; hidden layout at 100/150/200 percent; actual registry fixtures; no native interaction or production removal");
    return 0;
   } catch(Exception error) { Console.Error.WriteLine(error); return 1; }
  }
 }
}
