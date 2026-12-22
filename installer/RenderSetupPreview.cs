// Render actual WinForms controls without displaying or activating a window.
// Build with DeepSteamSetup.cs, SetupText.cs and /main:DeepSteamInstaller.SetupPreview.
// Arguments: output directory, then optional language codes (default: every language).
using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

namespace DeepSteamInstaller
{
    internal static class SetupPreview
    {
        private static object Field(object instance, string name)
        { return instance.GetType().GetField(name, BindingFlags.Instance | BindingFlags.NonPublic).GetValue(instance); }

        private static void CreateHandles(Control parent)
        {
            IntPtr ignored = parent.Handle;
            foreach (Control child in parent.Controls) CreateHandles(child);
            parent.PerformLayout();
        }

        private static void Render(Form form, string target, float scale)
        {
            using (form)
            {
                Size original = form.ClientSize;
                form.FormBorderStyle = FormBorderStyle.None;
                form.ShowInTaskbar = false; form.Opacity = 1;
                form.AutoScaleMode = AutoScaleMode.None;
                form.ClientSize = original;
                if (scale != 1) form.Scale(new SizeF(scale, scale));
                form.ClientSize = new Size((int)Math.Ceiling(original.Width * scale), (int)Math.Ceiling(original.Height * scale));
                CreateHandles(form);
                if (form.Visible) throw new InvalidOperationException("Preview must remain hidden");
                using (Bitmap image = new Bitmap(form.ClientSize.Width, form.ClientSize.Height))
                {
                    form.DrawToBitmap(image, new Rectangle(Point.Empty, form.ClientSize));
                    image.Save(target, ImageFormat.Png);
                }
                if (form.Visible) throw new InvalidOperationException("Preview unexpectedly displayed a window");
            }
        }

        private static InstallerForm Installer(bool failed)
        { return Installer(failed, false); }

        private static InstallerForm Installer(bool failed, bool installing)
        {
            InstallerForm form = new InstallerForm("--install");
            ((SetupHero)Field(form, "hero")).Phase = 2.4;
            ((TextBox)Field(form, "directory")).Text = @"D:\DeepSteam";
            if (installing)
            {
                // A representative mid-install frame: extraction at 58 percent,
                // the mark lit to the matching overall share. Static values only.
                SetupHero hero = (SetupHero)Field(form, "hero");
                hero.Progress = 0.10 + 0.45 * 0.58; hero.Busy = true;
                ((Label)Field(form, "phaseLabel")).Text = SetupText.T("phase.extracting");
                ((Label)Field(form, "progressValue")).Text = "58%";
                ((Label)Field(form, "state")).Text = SetupText.T("state.extracting");
                SetupProgress bar = (SetupProgress)Field(form, "progress");
                bar.Value = 58; bar.Snap(); bar.Busy = true; bar.Phase = 0.9;
            }
            if (failed)
            {
                ((Label)Field(form, "phaseLabel")).Text = SetupText.T("phase.needsAttention");
                ((Label)Field(form, "phaseLabel")).ForeColor = SetupTheme.Destructive;
                ((Label)Field(form, "state")).Text = SetupText.F("state.notFinished", SetupText.T("err.diskSpace").Replace("{0}", "48"));
                SetupProgress bar = (SetupProgress)Field(form, "progress");
                bar.Failed = true; bar.Style = ProgressBarStyle.Marquee; bar.Phase = 1;
            }
            return form;
        }

        private static UninstallForm Uninstall(UninstallContext context)
        {
            UninstallForm form = new UninstallForm(context, true);
            ((SetupHero)Field(form, "hero")).Phase = 2.4;
            return form;
        }

        // A representative frame with 45 percent of the items removed. Static values only.
        private static UninstallForm Uninstalling(UninstallContext context)
        {
            UninstallForm form = Uninstall(context);
            SetupHero hero = (SetupHero)Field(form, "hero");
            hero.Busy = true;
            form.ResetProgress(1);
            form.ApplyProgress(new UninstallProgress { RunId = 1, Phase = "remove", Message = SetupText.T("uprog.removing"),
                Completed = 45, Attempted = 45, Total = 100, ElapsedMilliseconds = 12000 });
            SetupProgress bar = (SetupProgress)Field(form, "progress");
            bar.Visible = true; bar.Snap(); bar.Busy = true; bar.Phase = 0.9;
            return form;
        }

        [STAThread]
        private static int Main(string[] args)
        {
            try
            {
                if (args.Length < 1) throw new ArgumentException("Specify a preview output directory");
                Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
                string[] languages = args.Length > 1 ? new string[args.Length - 1] : SetupText.Languages;
                if (args.Length > 1) Array.Copy(args, 1, languages, 0, languages.Length);
                int rendered = 0;
                foreach (string language in languages)
                {
                    SetupText.Use(language);
                    if (SetupText.Language != language) throw new ArgumentException("Unknown language: " + language);
                    rendered += RenderAll(Path.Combine(args[0], language));
                }
                string result = "{\"passed\":true,\"languages\":" + languages.Length + ",\"rendered_forms\":" + rendered + ",\"foreground_windows_shown\":0,\"install_or_uninstall_actions_run\":0,\"preserve_data_default\":true,\"confirmation_defaults_to_continue\":true}";
                File.WriteAllText(Path.Combine(args[0], "preview-result.json"), result, new UTF8Encoding(false));
                Console.WriteLine(result); return 0;
            }
            catch (Exception error) { Console.Error.WriteLine(error); return 1; }
        }

        private static int RenderAll(string directory)
        {
            {
                string[] args = { directory };
                Directory.CreateDirectory(args[0]);
                Render(Installer(false), Path.Combine(args[0], "install.png"), 1);
                Render(Installer(false), Path.Combine(args[0], "install-150.png"), 1.5F);
                Render(Installer(true), Path.Combine(args[0], "install-error.png"), 1);
                Render(Installer(false, true), Path.Combine(args[0], "install-progress.png"), 1);
                var context = new UninstallContext { Root = @"D:\DeepSteam", Version = Program.Version, Id = "preview-only" };
                using (var form = new UninstallForm(context, true))
                {
                    CheckBox removeData = (CheckBox)Field(form, "removeData");
                    if (removeData.Checked) throw new Exception("Uninstall must preserve data by default");
                    Size boxSize = removeData.GetPreferredSize(Size.Empty);
                    if (boxSize.Width < 16 || boxSize.Height < 20)
                        throw new Exception("An empty caption must not hide the uninstall checkbox");
                }
                Render(Uninstall(context), Path.Combine(args[0], "uninstall.png"), 1);
                Render(Uninstall(context), Path.Combine(args[0], "uninstall-150.png"), 1.5F);
                Render(Uninstalling(context), Path.Combine(args[0], "uninstall-progress.png"), 1);
                using (var question = new SetupDialog(SetupText.T("dialog.cancelInstallQuestion"), "DeepSteam", true))
                {
                    if (((Button)question.AcceptButton).DialogResult != DialogResult.No ||
                        ((Button)question.CancelButton).DialogResult != DialogResult.No)
                        throw new Exception("Enter/Escape must keep installation running");
                }
                Render(new SetupDialog(SetupText.T("dialog.cancelInstallQuestion"), "DeepSteam", true), Path.Combine(args[0], "confirmation.png"), 1);
                Render(new SetupDialog(SetupText.F("uninstall.fail.generic", SetupText.T("uninstall.pendingStatus")), SetupText.T("uninstall.notFinishedTitle"), false), Path.Combine(args[0], "uninstall-warning.png"), 1);
                return 9;
            }
        }
    }
}
