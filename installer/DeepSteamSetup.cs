// DeepSteam Windows installer and launcher. Modified integration code, 2026-10-10.
// Build a small PE with .NET Framework 4.x csc; append the reviewed Zip64 payload.
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.ExceptionServices;
using System.Runtime.InteropServices;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32.SafeHandles;
using Microsoft.Win32;

namespace DeepSteamInstaller
{
    internal static class Program
    {
        internal const string Version = "2026.12.24-r11.9.5super";
        internal const string InstallingMarker = ".deepsteam-installing";
        internal const string InstalledMarker = ".deepsteam-installed";

        // Version recorded by the install markers in root ("DeepSteam <version>" on the
        // first line), or null when root holds neither marker or cannot be read.
        internal static string MarkerVersion(string root)
        {
            foreach (string name in new string[] { InstalledMarker, InstallingMarker })
            {
                try
                {
                    string path = Path.Combine(root, name);
                    if (!File.Exists(path)) continue;
                    string first = File.ReadAllText(path, Encoding.UTF8).Split(new char[] { '\r', '\n' })[0].Trim();
                    return first.StartsWith("DeepSteam ", StringComparison.Ordinal) ? first.Substring(10).Trim() : "";
                }
                catch (IOException) { return ""; }
                catch (UnauthorizedAccessException) { return ""; }
                catch (ArgumentException) { return null; }
                catch (NotSupportedException) { return null; }
            }
            return null;
        }

        // "2026.12.21-r11.7" -> "r11.7"; used to name a side-by-side folder.
        internal static string ShortVersion(string version)
        {
            int dash = version.IndexOf('-');
            string tail = dash >= 0 ? version.Substring(dash + 1) : version;
            return Regex.Replace(tail, "[^A-Za-z0-9._-]", "");
        }

        // The installed runtime can be updated independently of this launcher.
        // This is display-only; installer/uninstaller ownership stays pinned.
        internal static string DisplayVersion(string root)
        {
            try
            {
                if (!File.Exists(Path.Combine(root, InstalledMarker))) return Version;
                using (FileStream file = File.OpenRead(Path.Combine(root, "RELEASE-IDENTITY.json")))
                {
                    ReleaseDisplay identity = new DataContractJsonSerializer(typeof(ReleaseDisplay)).ReadObject(file) as ReleaseDisplay;
                    if (identity != null && identity.Product == "DeepSteam" && identity.Version != null &&
                        Regex.IsMatch(identity.Version, @"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$"))
                        return identity.Version;
                }
            }
            catch { }
            return Version;
        }

        [DataContract]
        private sealed class ReleaseDisplay
        {
            [DataMember(Name = "product")] public string Product { get; set; }
            [DataMember(Name = "version")] public string Version { get; set; }
        }

        [STAThread]
        private static int Main(string[] args)
        {
            AppContext.SetSwitch("Switch.System.IO.UseLegacyPathHandling", false);
            AppContext.SetSwitch("Switch.System.IO.BlockLongPaths", false);
            if (args.Length == 3 && args[0] == SeparateUnpack.Argument) return SeparateUnpack.RunCopy(args[1], args[2]);
            if (args.Length == 5 && (args[0] == "--refresh-uninstall" || args[0] == "--check-uninstall-update"))
            {
                try
                {
                    UninstallUpgrade.Refresh(args[1], args[2], args[3], args[4], args[0] == "--check-uninstall-update");
                    return 0;
                }
                catch (Exception error) { Console.Error.WriteLine("FAIL " + error.Message); return 1; }
            }
            if (args.Length == 3 && args[0] == "--check-uninstall")
            {
                try { UninstallUpgrade.Check(args[1], args[2]); return 0; }
                catch (Exception error) { Console.Error.WriteLine("FAIL " + error.Message); return 1; }
            }
            if (args.Length == 3 && args[0] == "--bind-uninstall-data")
            {
                try { UninstallRegistration.BindData(args[1], args[2]); Console.WriteLine("PASS bound dedicated DeepSteam data for optional uninstall cleanup"); return 0; }
                catch { Console.Error.WriteLine("FAIL data ownership could not be verified; existing files were retained"); return 1; }
            }
            if (args.Length == 2 && args[0] == "--register-uninstall")
            {
                try
                {
                    string root = UninstallRegistration.Root(args[1]);
                    Package.ValidateInstalledManifest(root);
                    UninstallRegistration.Register(root);
                    Console.WriteLine("PASS registered per-user DeepSteam uninstaller"); return 0;
                }
                catch { Console.Error.WriteLine("FAIL installation inventory could not be verified; no uninstall permission was granted"); return 1; }
            }
            if (Uninstaller.IsUninstaller(Application.ExecutablePath) ||
                (args.Length > 0 && args[0] == "--uninstall"))
                return Uninstaller.Open(args);
            if (args.Length > 0 && (args[0] == "--install-to" || args[0] == "--resume-install-to"))
            {
                try
                {
                    if (args.Length < 2) throw new ArgumentException(SetupText.T("err.noInstallLocation"));
                    string root = Path.GetFullPath(args[1]).TrimEnd('\\');
                    if (!Path.IsPathRooted(args[1]) || root.StartsWith("\\\\") || root.Length <= 3)
                        throw new IOException(SetupText.T("err.absoluteLocalPath"));
                    if (root.Length > 100) throw new IOException(SetupText.T("err.pathTooLong"));
                    Package.EnsureNoReparsePoint(root);
                    bool resume = args[0] == "--resume-install-to";
                    if (resume)
                    {
                        string marker = Path.Combine(root, InstallingMarker);
                        if (!Directory.Exists(root) || !File.Exists(marker) ||
                            File.Exists(Path.Combine(root, InstalledMarker)) ||
                            File.ReadAllText(marker, Encoding.UTF8).Trim() != "DeepSteam " + Version)
                            throw new IOException(SetupText.T("err.resumeOnlyUnfinished"));
                    }
                    else if (Directory.Exists(root) && Directory.GetFileSystemEntries(root).Length > 0)
                        throw new IOException(SetupText.T("err.autoInstallEmptyOnly"));
                    PayloadSummary summary = Package.Validate();
                    Package.EnsureDiskSpace(root, summary.Bytes);
                    Directory.CreateDirectory(root);
                    File.WriteAllText(Path.Combine(root, InstallingMarker), "DeepSteam " + Version, new UTF8Encoding(false));
                    Package.Unpack(root, Console.WriteLine, delegate(int value) { }, delegate { return false; });
                    string installedExe = Path.Combine(root, "DeepSteam.exe");
                    if (!File.Exists(installedExe) && !String.Equals(installedExe, Application.ExecutablePath, StringComparison.OrdinalIgnoreCase))
                        Package.WriteBootstrap(Application.ExecutablePath, installedExe);
                    RunHeadlessScript(root, "Install-DeepSteam.ps1", true);
                    File.WriteAllText(Path.Combine(root, InstalledMarker), "DeepSteam " + Version + "\r\n" + DateTime.UtcNow.ToString("o"), new UTF8Encoding(false));
                    Package.WhenFree(delegate { File.Delete(Path.Combine(root, InstallingMarker)); });
                    UninstallRegistration.Register(root);
                    if (Array.IndexOf(args, "--shortcuts") >= 0) InstallerForm.CreateShortcuts(root);
                    Console.WriteLine("PASS DeepSteam installation: " + root);
                    bool noLaunch = Array.IndexOf(args, "--no-launch") >= 0;
                    if (!noLaunch) RunHeadlessScript(root, "Start-DeepSteam.ps1", false);
                    return 0;
                }
                catch (Exception ex) { Console.Error.WriteLine("FAIL " + ex.Message); return 1; }
            }
            if (args.Length > 0 && args[0] == "--self-test")
            {
                try
                {
                    PayloadSummary result = Package.Validate();
                    string report = "PASS DeepSteam " + Version + "; files=" + result.Files +
                        "; uncompressedBytes=" + result.Bytes + "; install/start/stop scripts present; safe paths verified.";
                    Console.WriteLine(report);
                    if (args.Length > 1) File.WriteAllText(args[1], report + Environment.NewLine, new UTF8Encoding(false));
                    return 0;
                }
                catch (Exception ex)
                {
                    string report = "FAIL " + ex.Message;
                    Console.Error.WriteLine(report);
                    if (args.Length > 1) File.WriteAllText(args[1], report + Environment.NewLine, new UTF8Encoding(false));
                    return 1;
                }
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            string action = InstallLocation.InitialAction(Application.ExecutablePath,
                args.Length > 0 ? args[0] : "", args.Length == 0,
                File.Exists(Path.Combine(Path.GetDirectoryName(Application.ExecutablePath), InstalledMarker)));
            Application.Run(new InstallerForm(action));
            return 0;
        }

        private static void RunHeadlessScript(string root, string name, bool containChildren)
        {
            ProcessStartInfo info = new ProcessStartInfo();
            info.FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "WindowsPowerShell", "v1.0", "powershell.exe");
            info.Arguments = "-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File " + InstallerForm.Quote(Path.Combine(root, "installer", name)) + " -InstallRoot " + InstallerForm.Quote(root);
            info.WorkingDirectory = root;
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.RedirectStandardOutput = info.RedirectStandardError = true;
            info.StandardOutputEncoding = info.StandardErrorEncoding = Encoding.UTF8;
            using (Process process = new Process())
            using (KillJob job = containChildren ? new KillJob() : null)
            {
                process.StartInfo = info;
                process.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e) { if (e.Data != null) Console.WriteLine(e.Data); };
                process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e) { if (e.Data != null) Console.Error.WriteLine(e.Data); };
                process.Start();
                try { if (job != null) job.Add(process); }
                catch { try { process.Kill(); } catch { } throw; }
                process.BeginOutputReadLine();
                process.BeginErrorReadLine();
                process.WaitForExit();
                if (process.ExitCode != 0) throw new IOException(SetupText.F("err.scriptExitCode", name, process.ExitCode));
            }
        }
    }

    internal sealed class PayloadSummary
    {
        internal int Files;
        internal long Bytes;
    }

    internal static class Package
    {
        // Exactly 64 bytes: magic[16], offset[8], length[8], SHA256[32].
        // Zip offsets are relative to the payload segment, never to the PE file.
        private static readonly byte[] TrailerMagic = Encoding.ASCII.GetBytes("DeepSteamZip64v1");
        // 64 bytes just before the payload: magic[16], offset[8], length[8], SHA256[32] of a
        // separate copy of this program. A code-signed build signs that copy on its own, so
        // the DeepSteam.exe and Uninstall-DeepSteam.exe written from it keep a signature.
        private static readonly byte[] BootMagic = Encoding.ASCII.GetBytes("DeepSteamBoot001");
        // The program without a payload stays well below this; a file above it carries one.
        private const long LargestProgram = 4 * 1024 * 1024;
        private static bool payloadHashVerified;
        // The small copy that unpacks, and tests, point this at a package; the installer reads itself.
        internal static string PackagePath;
        private static PayloadSummary validatedSummary;
        private static readonly string[] Required = {
            "installer/Install-DeepSteam.ps1", "installer/Start-DeepSteam.ps1", "installer/Stop-DeepSteam.ps1"
        };

        internal static Stream Open(Action<int> progress = null)
        {
            FileStream file = new FileStream(PackagePath ?? Application.ExecutablePath, FileMode.Open, FileAccess.Read,
                FileShare.Read, 128 * 1024, FileOptions.SequentialScan);
            try
            {
                if (file.Length < 64) throw new InvalidDataException(SetupText.T("err.packageIncomplete"));
                byte[] trailer = new byte[64];
                long trailerAt = FindTrailer(file, trailer);
                bool embedded = trailerAt >= 0;
                if (!embedded)
                {
                    // A download that broke off has lost the end of the payload.
                    if (file.Length > LargestProgram) throw new InvalidDataException(SetupText.T("err.packageIncomplete"));
                    // Windows refuses PE files larger than 4 GiB. Such releases
                    // keep the exact same verified payload next to a small EXE.
                    string companion = Path.ChangeExtension(Application.ExecutablePath, ".payload.dat");
                    if (!File.Exists(companion)) throw new InvalidDataException(SetupText.T("err.payloadMissingCompanion"));
                    file.Dispose();
                    file = new FileStream(companion, FileMode.Open, FileAccess.Read,
                        FileShare.Read, 128 * 1024, FileOptions.SequentialScan);
                    if (file.Length < 64) throw new InvalidDataException(SetupText.T("err.payloadFileIncomplete"));
                    trailerAt = file.Length - 64;
                    file.Seek(trailerAt, SeekOrigin.Begin);
                    ReadExactly(file, trailer, 0, trailer.Length);
                }
                for (int i = 0; i < TrailerMagic.Length; i++)
                    if (trailer[i] != TrailerMagic[i]) throw new InvalidDataException(SetupText.T("err.payloadMissing"));
                long offset = BitConverter.ToInt64(trailer, 16);
                long length = BitConverter.ToInt64(trailer, 24);
                if (offset < (embedded ? 1 : 0) || length < 22 || offset > trailerAt || length != trailerAt - offset)
                    throw new InvalidDataException(SetupText.T("err.payloadLocation"));
                PayloadSegmentStream stream = new PayloadSegmentStream(file, offset, length);
                if (!payloadHashVerified)
                {
                    byte[] actual;
                    actual = HashWithProgress(stream, progress);
                    int difference = 0;
                    for (int i = 0; i < actual.Length; i++) difference |= actual[i] ^ trailer[32 + i];
                    if (difference != 0) throw new InvalidDataException(SetupText.T("err.packageIntegrity"));
                    payloadHashVerified = true;
                }
                stream.Position = 0;
                if (progress != null) progress(100);
                return stream;
            }
            catch { file.Dispose(); throw; }
        }

        // SHA256.Create() selects the managed implementation on .NET Framework.
        // The CNG provider computes the identical digest with the operating
        // system's (hardware-accelerated) implementation, several times faster.
        internal static SHA256 CreateSha256()
        {
            try { return new SHA256Cng(); }
            catch (PlatformNotSupportedException) { }
            catch (CryptographicException) { }
            return SHA256.Create();
        }

        internal static byte[] HashWithProgress(Stream stream, Action<int> progress)
        {
            // Two buffers: the next block is read while the current one is
            // hashed. Blocks are still hashed strictly in order, so the digest
            // is the same as a sequential read; only disk wait time overlaps.
            byte[] current = new byte[1024 * 1024], next = new byte[1024 * 1024];
            long complete = 0, total = stream.Length - stream.Position;
            int last = -1;
            IAsyncResult pending = null;
            using (SHA256 sha = CreateSha256())
            {
                try
                {
                    int read = stream.Read(current, 0, current.Length);
                    while (read != 0)
                    {
                        pending = stream.BeginRead(next, 0, next.Length, null, null);
                        sha.TransformBlock(current, 0, read, current, 0); complete += read;
                        int value = total == 0 ? 100 : (int)(complete * 100 / total);
                        if (progress != null && value != last) { last = value; progress(value); }
                        IAsyncResult finished = pending; pending = null;
                        read = stream.EndRead(finished);
                        byte[] swap = current; current = next; next = swap;
                    }
                }
                finally
                {
                    // A cancelled check must not leave a read running on a
                    // stream that the caller is about to close.
                    if (pending != null) { try { stream.EndRead(pending); } catch (IOException) { } catch (ObjectDisposedException) { } }
                }
                sha.TransformFinalBlock(new byte[0], 0, 0); return sha.Hash;
            }
        }

        internal static void WriteBootstrap(string source, string destination)
        {
            // The uninstaller needs only the small PE prefix. Copying an entire
            // appended distribution makes the installed entry fail its size gate.
            using (FileStream file = new FileStream(source, FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                long length = file.Length, start = 0;
                byte[] expected = null;
                if (length > LargestProgram)
                {
                    byte[] trailer = new byte[64];
                    long trailerAt = FindTrailer(file, trailer);
                    long offset = BitConverter.ToInt64(trailer, 16), payloadLength = BitConverter.ToInt64(trailer, 24);
                    if (trailerAt < 0 || offset < 64 || offset > LargestProgram ||
                        payloadLength < 22 || payloadLength != trailerAt - offset)
                        throw new InvalidDataException(SetupText.T("err.uninstallerBoundary"));
                    // Older layouts carry no separate copy: the program is the PE prefix.
                    if (!ReadBootRecord(file, offset, out start, out length, out expected)) { start = 0; length = offset; }
                }
                if (length < 64) throw new InvalidDataException(SetupText.T("err.uninstallerIncomplete"));
                file.Position = start;
                byte[] bootstrap = new byte[(int)length]; ReadExactly(file, bootstrap, 0, bootstrap.Length);
                if (expected != null)
                {
                    byte[] actual;
                    using (SHA256 sha = CreateSha256()) actual = sha.ComputeHash(bootstrap);
                    int difference = 0;
                    for (int i = 0; i < actual.Length; i++) difference |= actual[i] ^ expected[i];
                    if (difference != 0) throw new InvalidDataException(SetupText.T("err.uninstallerChecksum"));
                }
                if (bootstrap[0] != 'M' || bootstrap[1] != 'Z') throw new InvalidDataException(SetupText.T("err.uninstallerInvalid"));
                File.WriteAllBytes(destination, bootstrap);
            }
        }

        // Where the package's own bytes end. Authenticode signing appends a certificate
        // table (after up to 7 zero bytes of alignment) and records it in the PE header's
        // security directory; everything before it is the unsigned layout.
        internal static long ContentEnd(FileStream file)
        {
            long length = file.Length;
            if (length < 0x40) return length;
            byte[] header = new byte[8];
            file.Seek(0, SeekOrigin.Begin); ReadExactly(file, header, 0, 2);
            if (header[0] != 'M' || header[1] != 'Z') return length;
            file.Seek(0x3C, SeekOrigin.Begin); ReadExactly(file, header, 0, 4);
            long pe = BitConverter.ToUInt32(header, 0);
            if (pe < 0x40 || pe > length - 24 - 2) return length;
            file.Seek(pe, SeekOrigin.Begin); ReadExactly(file, header, 0, 4);
            if (header[0] != 'P' || header[1] != 'E' || header[2] != 0 || header[3] != 0) return length;
            file.Seek(pe + 4 + 16, SeekOrigin.Begin); ReadExactly(file, header, 0, 2);
            int optionalSize = BitConverter.ToUInt16(header, 0);
            file.Seek(pe + 24, SeekOrigin.Begin); ReadExactly(file, header, 0, 2);
            int magic = BitConverter.ToUInt16(header, 0);
            int directories = magic == 0x20b ? 112 : magic == 0x10b ? 96 : -1;
            if (directories < 0 || directories + 5 * 8 > optionalSize || pe + 24 + directories + 5 * 8 > length) return length;
            file.Seek(pe + 24 + directories - 4, SeekOrigin.Begin); ReadExactly(file, header, 0, 4);
            if (BitConverter.ToUInt32(header, 0) < 5) return length;
            file.Seek(pe + 24 + directories + 4 * 8, SeekOrigin.Begin); ReadExactly(file, header, 0, 8);
            long table = BitConverter.ToUInt32(header, 0), size = BitConverter.ToUInt32(header, 4);
            if (size == 0) return length;
            if (table < pe || table + size != length) throw new InvalidDataException(SetupText.T("err.signatureLayout"));
            return table;
        }

        // Position of the 64-byte payload trailer, or -1 when this file has none.
        internal static long FindTrailer(FileStream file, byte[] trailer)
        {
            long end = ContentEnd(file);
            for (int padding = 0; padding < 8; padding++)
            {
                long at = end - 64 - padding;
                if (at < 0) break;
                file.Seek(at, SeekOrigin.Begin);
                ReadExactly(file, trailer, 0, 64);
                if (!HasTrailerMagic(trailer)) continue;
                bool zeros = true;
                for (int i = 0; i < padding; i++) if (file.ReadByte() != 0) zeros = false;
                if (zeros) return at;
            }
            return -1;
        }

        private static bool ReadBootRecord(FileStream file, long payloadOffset, out long start, out long length, out byte[] sha)
        {
            start = 0; length = 0; sha = null;
            byte[] record = new byte[64];
            file.Seek(payloadOffset - 64, SeekOrigin.Begin);
            ReadExactly(file, record, 0, 64);
            for (int i = 0; i < BootMagic.Length; i++) if (record[i] != BootMagic[i]) return false;
            start = BitConverter.ToInt64(record, 16); length = BitConverter.ToInt64(record, 24);
            if (start < 64 || length < 64 || start + length != payloadOffset - 64)
                throw new InvalidDataException(SetupText.T("err.uninstallerBoundary"));
            sha = new byte[32]; Array.Copy(record, 32, sha, 0, 32);
            return true;
        }

        private static bool HasTrailerMagic(byte[] trailer)
        {
            for (int i = 0; i < TrailerMagic.Length; i++) if (trailer[i] != TrailerMagic[i]) return false;
            return true;
        }

        private static void ReadExactly(Stream stream, byte[] buffer, int offset, int count)
        {
            while (count > 0)
            {
                int read = stream.Read(buffer, offset, count);
                if (read == 0) throw new EndOfStreamException(SetupText.T("err.packageTruncated"));
                offset += read; count -= read;
            }
        }

        internal static string EntryPath(string name)
        {
            string normalized = name.Replace('\\', '/');
            if (String.IsNullOrEmpty(normalized) || normalized.StartsWith("/") || normalized.IndexOf(':') >= 0 || normalized.IndexOf('\0') >= 0)
                throw new InvalidDataException(SetupText.T("err.unsafePath"));
            string[] parts = normalized.Split('/');
            for (int i = 0; i < parts.Length; i++)
            {
                string part = parts[i];
                if (part == ".." || part == "." || (part.Length == 0 && i != parts.Length - 1) ||
                    part.EndsWith(".") || part.EndsWith(" ") || part.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0)
                    throw new InvalidDataException(SetupText.T("err.unsafePath"));
                string stem = part.Split('.')[0].ToUpperInvariant();
                if (Regex.IsMatch(stem, "^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$"))
                    throw new InvalidDataException(SetupText.T("err.reservedName"));
            }
            return normalized;
        }

        internal static PayloadSummary Validate(Action<int> progress = null)
        {
            // The payload bytes are hashed once per process (payloadHashVerified);
            // their central directory then gives the same answer every time.
            if (validatedSummary != null)
            {
                if (progress != null) progress(100);
                return new PayloadSummary { Files = validatedSummary.Files, Bytes = validatedSummary.Bytes };
            }
            PayloadSummary summary = new PayloadSummary();
            HashSet<string> names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            using (Stream stream = Open(progress))
            using (ZipArchive zip = new ZipArchive(stream, ZipArchiveMode.Read, false))
            {
                foreach (ZipArchiveEntry entry in zip.Entries)
                {
                    string normalized = EntryPath(entry.FullName);
                    if (!names.Add(normalized.TrimEnd('/'))) throw new InvalidDataException(SetupText.T("err.duplicatePath"));
                    if ((entry.ExternalAttributes >> 16 & 0xF000) == 0xA000)
                        throw new InvalidDataException(SetupText.T("err.symlinkInPackage"));
                    if (!normalized.EndsWith("/")) { summary.Files++; checked { summary.Bytes += entry.Length; } }
                }
            }
            foreach (string required in Required)
                if (!names.Contains(required)) throw new InvalidDataException(SetupText.F("err.packageMissingFile", required));
            if (summary.Files == 0) throw new InvalidDataException(SetupText.T("err.packageEmpty"));
            validatedSummary = new PayloadSummary { Files = summary.Files, Bytes = summary.Bytes };
            return summary;
        }
        internal static void ValidateInstalledManifest(string root)
        {
            // Overlay registration must be invoked from the reviewed installer
            // EXE + payload pair. A local marker alone is never sufficient.
            Validate();
            using (Stream stream = Open())
            using (ZipArchive zip = new ZipArchive(stream, ZipArchiveMode.Read, false))
            {
                ZipArchiveEntry manifest = zip.GetEntry("installer/payload-manifest.json");
                if (manifest == null || manifest.Length > 64 * 1024 * 1024) throw new IOException(SetupText.T("err.manifestMissing"));
                string expected;
                using (Stream input = manifest.Open())
                using (SHA256 sha = CreateSha256()) expected = BitConverter.ToString(sha.ComputeHash(input)).Replace("-", "").ToLowerInvariant();
                if (UninstallRegistration.Sha(Path.Combine(root, "installer", "payload-manifest.json")) != expected)
                    throw new IOException(SetupText.T("err.manifestMismatch"));
            }
        }

        internal static void EnsureNoReparsePoint(string path)
        {
            DirectoryInfo current = new DirectoryInfo(Extended(path));
            while (current != null)
            {
                if (current.Exists && (current.Attributes & FileAttributes.ReparsePoint) != 0)
                    throw new IOException(SetupText.T("err.noReparseFolder"));
                current = current.Parent;
            }
        }

        internal static void EnsureDiskSpace(string root, long bytes)
        {
            DriveInfo drive = new DriveInfo(Path.GetPathRoot(root));
            if (!drive.IsReady) throw new IOException(SetupText.T("err.driveNotReady"));
            if (!String.Equals(drive.DriveFormat, "NTFS", StringComparison.OrdinalIgnoreCase))
                throw new IOException(SetupText.T("err.needNtfs"));
            long required = checked(bytes + 512L * 1024L * 1024L);
            if (drive.AvailableFreeSpace < required)
                throw new IOException(SetupText.F("err.diskSpace", (required + 1073741823L) / 1073741824L));
        }

        internal static string Extended(string path)
        {
            if (path.StartsWith(@"\\?\", StringComparison.Ordinal)) return path;
            string absolute = Path.GetFullPath(path);
            if (absolute.StartsWith(@"\\", StringComparison.Ordinal)) return @"\\?\UNC\" + absolute.Substring(2);
            return @"\\?\" + absolute;
        }

        // Files at least this large get their final length reserved before the
        // copy, so NTFS allocates them once instead of growing them per write.
        private const long PreallocateBytes = 1024 * 1024;
        // Receipt of files whose decompressed bytes matched payload-manifest.json
        // while this run wrote them. installer/prepare_install.py reads it, skips
        // re-reading those files only if their size and write time are unchanged,
        // and deletes it. It lives in runtime\temp, which uninstall never owns.
        internal const string ExtractReceipt = @"runtime\temp\extract-verified.tsv";
        internal const string ExtractReceiptHeader = "DeepSteam extract receipt v1";

        // name -> { bytes, sha256 } from the payload's own manifest, plus the
        // manifest's SHA-256. Null when it is missing or unreadable; then no
        // receipt is written and every file is hashed after extraction.
        private static Dictionary<string, string[]> ReadManifestRows(ZipArchive zip, out string manifestSha)
        {
            manifestSha = null;
            try
            {
                ZipArchiveEntry manifest = zip.GetEntry("installer/payload-manifest.json");
                if (manifest == null || manifest.Length > 64 * 1024 * 1024) return null;
                byte[] bytes;
                using (Stream input = manifest.Open())
                using (MemoryStream copy = new MemoryStream((int)manifest.Length))
                { input.CopyTo(copy); bytes = copy.ToArray(); }
                using (SHA256 sha = CreateSha256()) manifestSha = BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant();
                Assembly assembly = Assembly.Load("System.Web.Extensions, Version=4.0.0.0, Culture=neutral, PublicKeyToken=31bf3856ad364e35");
                Type type = assembly.GetType("System.Web.Script.Serialization.JavaScriptSerializer", true);
                object serializer = Activator.CreateInstance(type);
                type.GetProperty("MaxJsonLength").SetValue(serializer, 64 * 1024 * 1024, null);
                Dictionary<string, object> data = (Dictionary<string, object>)type.GetMethod("DeserializeObject")
                    .Invoke(serializer, new object[] { new UTF8Encoding(false).GetString(bytes) });
                Dictionary<string, string[]> rows = new Dictionary<string, string[]>(StringComparer.Ordinal);
                foreach (object raw in (object[])data["files"])
                {
                    Dictionary<string, object> row = (Dictionary<string, object>)raw;
                    string sha = (row["sha256"] as string ?? "").ToLowerInvariant();
                    if (!Regex.IsMatch(sha, "^[a-f0-9]{64}$")) return null;
                    rows[(string)row["path"]] = new string[] { Convert.ToInt64(row["bytes"]).ToString(System.Globalization.CultureInfo.InvariantCulture), sha };
                }
                return rows;
            }
            catch (Exception error)
            {
                if (error is OutOfMemoryException) throw;
                manifestSha = null; return null;
            }
        }

        // A virus scanner, a search index or a backup opens a file that was just written, for some
        // hundredths of a second up to a few seconds, and Windows refuses to move or delete it
        // meanwhile. One such file among 50,000 must not end the installation (ADR 0034).
        internal static void WhenFree(Action act)
        {
            for (int waited = 0; ; waited += 50)
            {
                try { act(); return; }
                catch (IOException error) { if (waited >= 10000 || !UninstallRetryQueue.SharingViolation(error)) throw; }
                Thread.Sleep(50);
            }
        }

        // Removes an unfinished file. Why it is unfinished matters more than a file that stays.
        private static void Discard(string temporary)
        {
            try { if (File.Exists(temporary)) WhenFree(delegate { File.Delete(temporary); }); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        // Exact-path removal of an earlier run's receipt; never a folder or a link.
        private static void RemoveExtractReceipt(string root)
        {
            string path = Extended(Path.Combine(root, ExtractReceipt));
            if (!File.Exists(path)) return;
            if ((File.GetAttributes(path) & (FileAttributes.ReparsePoint | FileAttributes.Directory)) != 0)
                throw new IOException(SetupText.T("err.fileLinkInLocation"));
            WhenFree(delegate { File.Delete(path); });
        }

        // Extracts through a small copy of this program when this one carries the package (see
        // SeparateUnpack), and in this process otherwise.
        internal static void Unpack(string root, Action<string> log, Action<int> progress, Func<bool> cancelled)
        {
            Validate();
            string package = PackagePath ?? Application.ExecutablePath;
            if (new FileInfo(package).Length <= LargestProgram || !SeparateUnpack.Run(package, root, log, progress, cancelled))
                Extract(root, log, progress, cancelled);
        }

        // For the small copy only: the program that started it has checked the whole package and
        // keeps it open. Each file is still compared with the manifest while it is unpacked.
        internal static void UseCheckedPackage(string path)
        {
            PackagePath = path;
            payloadHashVerified = true;
        }

        internal static void Extract(string root, Action<string> log, Action<int> progress, Func<bool> cancelled)
        {
            PayloadSummary summary = Validate();
            EnsureNoReparsePoint(root);
            string prefix = Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
            // In place; the finisher's threads count the files they moved there.
            int completed = 0;
            int unpacked = 0;
            int skipped = 0;
            long bytesDone = 0;
            int lastPercent = -1;
            // One reusable 1 MiB buffer. Deflate returns small blocks; they are
            // gathered here so each file is written with few, large writes.
            byte[] buffer = new byte[1024 * 1024];
            // Folders are checked for links and created once, when first reached,
            // instead of re-walking every ancestor for each file. All of them are
            // checked again before extraction is reported complete.
            HashSet<string> folders = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            // Only files written and checked by this run may ever be listed.
            RemoveExtractReceipt(root);
            StringBuilder receipt = null;
            string manifestSha = null;
            Dictionary<string, string[]> expectedRows = null;
            SHA256 fileHash = null;
            Action<long> report = delegate(long inFlight)
            {
                // Completed work in this phase: half by files, half by bytes, so
                // neither many tiny files nor one large file stalls the bar.
                double fileShare = summary.Files == 0 ? 1 : (double)Volatile.Read(ref completed) / summary.Files;
                double byteShare = summary.Bytes == 0 ? fileShare : (double)(Interlocked.Read(ref bytesDone) + inFlight) / summary.Bytes;
                int percent = Math.Max(0, Math.Min(100, (int)((fileShare + byteShare) * 50)));
                if (percent > lastPercent) { lastPercent = percent; progress(percent); }
            };
            try
            {
                using (FileFinisher finisher = new FileFinisher())
                using (Stream stream = Open())
                using (ZipArchive zip = new ZipArchive(stream, ZipArchiveMode.Read, false))
                {
                    expectedRows = ReadManifestRows(zip, out manifestSha);
                    if (expectedRows != null)
                    {
                        receipt = new StringBuilder(ExtractReceiptHeader).Append('\t').Append(manifestSha).Append('\n');
                        fileHash = CreateSha256();
                    }
                    foreach (ZipArchiveEntry entry in zip.Entries)
                    {
                        if (cancelled()) throw new OperationCanceledException();
                        string relative = EntryPath(entry.FullName).Replace('/', Path.DirectorySeparatorChar);
                        string target = Path.GetFullPath(Path.Combine(root, relative));
                        if (!target.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                            throw new InvalidDataException(SetupText.T("err.pathOutsideFolder"));
                        string folder = relative.EndsWith(Path.DirectorySeparatorChar.ToString()) ? target : Path.GetDirectoryName(target);
                        PrepareFolder(folder.TrimEnd(Path.DirectorySeparatorChar), folders);
                        if (relative.EndsWith(Path.DirectorySeparatorChar.ToString())) continue;
                        string extendedTarget = Extended(target);
                        if (File.Exists(extendedTarget))
                        {
                            if ((File.GetAttributes(extendedTarget) & FileAttributes.ReparsePoint) != 0)
                                throw new IOException(SetupText.T("err.fileLinkInLocation"));
                            // Never overwrite a prior installation's local edits or user data.
                            skipped++;
                            Interlocked.Increment(ref completed);
                            Interlocked.Add(ref bytesDone, entry.Length);
                        }
                        else
                        {
                            string temporary = Extended(target + ".deepsteam-" + Guid.NewGuid().ToString("N") + ".tmp");
                            string[] row = null;
                            bool hashing = expectedRows != null && expectedRows.TryGetValue(entry.FullName, out row) &&
                                row[0] == entry.Length.ToString(System.Globalization.CultureInfo.InvariantCulture);
                            if (hashing) fileHash.Initialize();
                            FileStream output = null;
                            bool handedOver = false;
                            try
                            {
                                long expected = entry.Length, written = 0;
                                output = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None);
                                using (Stream input = entry.Open())
                                {
                                    if (expected >= PreallocateBytes) output.SetLength(expected);
                                    int filled = 0, read;
                                    do
                                    {
                                        read = input.Read(buffer, filled, buffer.Length - filled);
                                        if (read > 0)
                                        {
                                            filled += read; written += read;
                                            if (written > expected) throw new InvalidDataException(SetupText.T("err.extractLength"));
                                        }
                                        if (filled > 0 && (read == 0 || filled == buffer.Length))
                                        {
                                            if (cancelled()) throw new OperationCanceledException();
                                            if (hashing) fileHash.TransformBlock(buffer, 0, filled, null, 0);
                                            output.Write(buffer, 0, filled); filled = 0;
                                            if (expected >= PreallocateBytes) report(written);
                                        }
                                    }
                                    while (read > 0);
                                }
                                // Count the decompressed bytes themselves: a reserved
                                // length must never stand in for missing data.
                                if (written != expected || output.Length != expected) throw new InvalidDataException(SetupText.T("err.extractLength"));
                                if (hashing)
                                {
                                    // The bytes being written must match the manifest before
                                    // the file is moved into place.
                                    fileHash.TransformFinalBlock(new byte[0], 0, 0);
                                    if (BitConverter.ToString(fileHash.Hash).Replace("-", "").ToLowerInvariant() != row[1])
                                        throw new InvalidDataException(SetupText.T("err.packageIntegrity"));
                                }
                                string name = entry.FullName;
                                finisher.Add(new UnpackedFile(name, output, temporary, extendedTarget, delegate
                                {
                                    if (hashing)
                                    {
                                        string line = UninstallRegistration.B64(name) + "\t" + row[0] + "\t" +
                                            File.GetLastWriteTimeUtc(extendedTarget).ToFileTimeUtc().ToString(System.Globalization.CultureInfo.InvariantCulture) +
                                            "\t" + row[1] + "\n";
                                        lock (receipt) receipt.Append(line);
                                    }
                                    Interlocked.Increment(ref completed);
                                    Interlocked.Add(ref bytesDone, expected);
                                }));
                                handedOver = true;
                            }
                            finally
                            {
                                if (!handedOver)
                                {
                                    if (output != null) output.Dispose();
                                    Discard(temporary);
                                }
                            }
                        }
                        if (++unpacked % 50 == 0 || entry.Length >= PreallocateBytes) report(0);
                    }
                    finisher.Complete(delegate { if (cancelled()) throw new OperationCanceledException(); report(0); });
                    report(0);
                }
            }
            finally { if (fileHash != null) fileHash.Dispose(); }
            // Final link check over every folder used by this run, so a link that
            // appeared while files were being written is still reported.
            foreach (string folder in folders)
                if (IsReparseFolder(folder)) throw new IOException(SetupText.T("err.noReparseFolder"));
            if (receipt != null)
            {
                string receiptPath = Path.Combine(root, ExtractReceipt);
                PrepareFolder(Path.GetDirectoryName(receiptPath), folders);
                string temporaryReceipt = Extended(receiptPath + "." + Guid.NewGuid().ToString("N") + ".tmp");
                try
                {
                    File.WriteAllBytes(temporaryReceipt, new UTF8Encoding(false).GetBytes(receipt.ToString()));
                    WhenFree(delegate { File.Move(temporaryReceipt, Extended(receiptPath)); });
                }
                finally { Discard(temporaryReceipt); }
            }
            log("Application files are ready: " + completed + " files" + (skipped > 0 ? "; existing files preserved: " + skipped + "." : "."));
        }

        private static bool IsReparseFolder(string path)
        {
            DirectoryInfo info = new DirectoryInfo(Extended(path));
            return info.Exists && (info.Attributes & FileAttributes.ReparsePoint) != 0;
        }

        // Same rule as EnsureNoReparsePoint: neither the folder nor any ancestor
        // may be a link. Ancestors already checked in this run are not walked again.
        private static void PrepareFolder(string folder, HashSet<string> verified)
        {
            if (verified.Contains(folder)) return;
            List<string> chain = new List<string>();
            string current = folder;
            while (!String.IsNullOrEmpty(current) && !verified.Contains(current))
            {
                chain.Add(current);
                current = Path.GetDirectoryName(current);
            }
            for (int i = chain.Count - 1; i >= 0; i--)
                if (IsReparseFolder(chain[i])) throw new IOException(SetupText.T("err.noReparseFolder"));
            Directory.CreateDirectory(Extended(folder));
            foreach (string checkedFolder in chain) verified.Add(checkedFolder);
        }
    }

    // An unpacked file on the way from its temporary name to its own.
    internal sealed class UnpackedFile
    {
        internal readonly string Name, Temporary, Target;
        internal readonly FileStream Output;
        internal readonly Action Placed;
        // While another program has the file open: since when, and when to try again.
        internal long HeldSince = -1, TryAgainAt;

        internal UnpackedFile(string name, FileStream output, string temporary, string target, Action placed)
        { Name = name; Output = output; Temporary = temporary; Target = target; Placed = placed; }
    }

    // Closes unpacked files and moves them into place on several threads. A virus scanner
    // reads each new file while its handle closes, so for tens of thousands of small files
    // that wait, not the disk, decides how long unpacking takes.
    //
    // Some scanners, search indexes and backups open a new file after that, and Windows refuses
    // to move or delete it meanwhile (ADR 0034). Such a file joins a line of its own while the
    // others go on: 50,000 files that are held for 0.3 seconds each would take hours one by one.
    internal sealed class FileFinisher : IDisposable
    {
        private const int Pause = 250;
        // How long one file may stay open elsewhere, and how long unfinished files are waited for
        // after a failure or a cancellation, in milliseconds.
        internal static int LongestHold = 60000, LongestCleaning = 10000;
        private readonly BlockingCollection<UnpackedFile> waiting = new BlockingCollection<UnpackedFile>(64);
        private readonly List<Thread> threads = new List<Thread>();
        private readonly Queue<UnpackedFile> held = new Queue<UnpackedFile>();
        private readonly Thread patient;
        private readonly Stopwatch clock = Stopwatch.StartNew();
        private volatile Exception error;
        private volatile bool abandoned;
        private long givenUpAt = -1;
        private bool lastWasAdded;

        internal FileFinisher()
        {
            for (int i = Math.Max(2, Math.Min(8, Environment.ProcessorCount)); i > 0; i--) threads.Add(Start(FinishAll));
            patient = Start(FinishHeld);
        }

        private static Thread Start(ThreadStart work)
        {
            Thread thread = new Thread(work) { IsBackground = true };
            thread.Start();
            return thread;
        }

        private void FinishAll()
        {
            foreach (UnpackedFile file in waiting.GetConsumingEnumerable()) Finish(file);
        }

        private void FinishHeld()
        {
            for (;;)
            {
                UnpackedFile file;
                lock (held)
                {
                    while (held.Count == 0)
                    {
                        if (lastWasAdded) return;
                        Monitor.Wait(held);
                    }
                    file = held.Dequeue();
                }
                int early = (int)(file.TryAgainAt - clock.ElapsedMilliseconds);
                if (early > 0) Thread.Sleep(early);
                Finish(file);
            }
        }

        // Every accepted file is moved into place, or removed after a failure or cancellation.
        private void Finish(UnpackedFile file)
        {
            bool keep = error == null && !abandoned;
            try
            {
                file.Output.Dispose();
                if (keep) { File.Move(file.Temporary, file.Target); file.Placed(); }
                else File.Delete(file.Temporary);
            }
            catch (Exception ex)
            {
                IOException refusal = ex as IOException;
                bool open = refusal != null && UninstallRetryQueue.SharingViolation(refusal);
                if (open && WaitsAgain(file, keep) || !keep) return;
                if (open) ex = new IOException(SetupText.F("err.fileHeld", file.Name), ex);
                lock (threads) if (error == null) error = ex;
                Finish(file);
            }
        }

        private bool WaitsAgain(UnpackedFile file, bool keep)
        {
            long now = clock.ElapsedMilliseconds;
            if (file.HeldSince < 0) file.HeldSince = now;
            if (!keep) Interlocked.CompareExchange(ref givenUpAt, now, -1);
            if (keep ? now - file.HeldSince >= LongestHold : now - Interlocked.Read(ref givenUpAt) >= LongestCleaning) return false;
            file.TryAgainAt = now + Pause;
            lock (held) { held.Enqueue(file); Monitor.Pulse(held); }
            return true;
        }

        internal void Add(UnpackedFile file)
        {
            ThrowFirstError();
            waiting.Add(file);
        }

        // Returns when every file is in place. `meanwhile` is called several times a second and may throw.
        internal void Complete(Action meanwhile)
        {
            Stop(meanwhile);
            ThrowFirstError();
        }

        private void Stop(Action meanwhile)
        {
            waiting.CompleteAdding();
            foreach (Thread thread in threads) while (!thread.Join(Pause)) meanwhile();
            lock (held) { lastWasAdded = true; Monitor.Pulse(held); }
            while (!patient.Join(Pause)) meanwhile();
        }

        private void ThrowFirstError()
        {
            if (error != null) ExceptionDispatchInfo.Capture(error).Throw();
        }

        public void Dispose()
        {
            abandoned = true;
            Stop(delegate { });
            waiting.Dispose();
        }
    }

    // Unpacks in a small copy of this program. While script files are written, Windows Defender
    // scans the program that writes them again and again. When that was the installer itself, with
    // its package of about 1 GB, each time took 4 seconds and an installation did not finish within
    // 40 minutes. The unpacked files are scanned exactly as before.
    internal static class SeparateUnpack
    {
        internal const string Argument = "--unpack";
        private const int Cancelled = 2;
        private static volatile bool stopped;

        // False when the copy could not be started; nothing has been unpacked then.
        internal static bool Run(string package, string root, Action<string> log, Action<int> progress, Func<bool> cancelled)
        {
            string folder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Temp", "DeepSteam-Setup-" + Guid.NewGuid().ToString("N"));
            string program = Path.Combine(folder, "DeepSteam-Setup.exe");
            StringBuilder failure = new StringBuilder();
            try
            {
                using (new FileStream(package, FileMode.Open, FileAccess.Read, FileShare.Read))
                using (Process process = new Process())
                {
                    ProcessStartInfo info = process.StartInfo;
                    info.FileName = program;
                    info.Arguments = Argument + " " + InstallerForm.Quote(package) + " " + InstallerForm.Quote(root);
                    info.UseShellExecute = false;
                    info.CreateNoWindow = true;
                    info.RedirectStandardInput = info.RedirectStandardOutput = info.RedirectStandardError = true;
                    info.StandardOutputEncoding = info.StandardErrorEncoding = Encoding.UTF8;
                    info.EnvironmentVariables["DEEPSTEAM_LANGUAGE"] = SetupText.Language;
                    process.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e)
                    {
                        int percent;
                        if (String.IsNullOrEmpty(e.Data)) return;
                        if (e.Data[0] != '%') log(e.Data);
                        else if (Int32.TryParse(e.Data.Substring(1), out percent)) progress(percent);
                    };
                    process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e)
                    {
                        if (e.Data != null) lock (failure) failure.AppendLine(e.Data);
                    };
                    string reason = null;
                    try
                    {
                        Directory.CreateDirectory(folder);
                        Package.WriteBootstrap(package, program);
                        process.Start();
                    }
                    catch (Win32Exception ex) { reason = ex.Message; }
                    catch (IOException ex) { reason = ex.Message; }
                    catch (UnauthorizedAccessException ex) { reason = ex.Message; }
                    if (reason != null)
                    {
                        log("Unpacking in the installer itself: " + reason);
                        return false;
                    }
                    process.BeginOutputReadLine();
                    process.BeginErrorReadLine();
                    // Closing its input asks the copy to stop, so it can remove unfinished files.
                    // It also stops by itself if this program ends.
                    bool stopping = false;
                    do
                    {
                        if (stopping || !cancelled()) continue;
                        stopping = true;
                        process.StandardInput.Close();
                    }
                    while (!process.WaitForExit(100));
                    process.WaitForExit();
                    if (process.ExitCode == Cancelled) throw new OperationCanceledException();
                    if (process.ExitCode != 0)
                    {
                        string message;
                        lock (failure) message = failure.ToString().Trim();
                        throw new IOException(message.Length > 0 ? message : SetupText.F("err.operationExitCode", process.ExitCode));
                    }
                    return true;
                }
            }
            finally { Remove(folder); }
        }

        // The copy: reports percentages as "%n", everything else as log lines.
        internal static int RunCopy(string package, string root)
        {
            using (StreamWriter output = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true })
            using (StreamWriter errors = new StreamWriter(Console.OpenStandardError(), new UTF8Encoding(false)) { AutoFlush = true })
            {
                try
                {
                    new Thread(WaitForEndOfInput) { IsBackground = true }.Start();
                    Package.UseCheckedPackage(package);
                    Package.Extract(root, output.WriteLine, delegate(int value) { output.WriteLine("%" + value); }, delegate { return stopped; });
                    return 0;
                }
                catch (OperationCanceledException) { return Cancelled; }
                catch (Exception ex)
                {
                    try { errors.WriteLine(ex.Message); } catch (IOException) { }
                    return 1;
                }
            }
        }

        private static void WaitForEndOfInput()
        {
            try { using (Stream input = Console.OpenStandardInput()) while (input.ReadByte() >= 0) { } }
            catch (IOException) { }
            stopped = true;
        }

        // A scanner may hold the program for a moment after it ends. What cannot be removed is one
        // small file in the user's temporary folder.
        private static void Remove(string folder)
        {
            for (int attempt = 0; Directory.Exists(folder) && attempt < 10; attempt++)
            {
                if (attempt > 0) Thread.Sleep(200);
                try { Directory.Delete(folder, true); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
        }
    }

    // A seekable 64-bit window into the appended archive. Disposing it closes the
    // file; neither the executable prefix nor the trailer is exposed to ZipArchive.
    internal sealed class PayloadSegmentStream : Stream
    {
        private readonly FileStream file;
        private readonly long start;
        private readonly long length;
        private long position;
        // ZipArchive hops over each local header's name and extra fields with a
        // short forward Seek. Reading those few bytes through FileStream's buffer
        // avoids repositioning the file, which discards and re-reads that buffer.
        private const int ShortSkip = 64 * 1024;
        private byte[] skipBuffer;

        internal PayloadSegmentStream(FileStream source, long offset, long count)
        {
            file = source; start = offset; length = count;
            file.Position = start;
        }

        public override bool CanRead { get { return true; } }
        public override bool CanSeek { get { return true; } }
        public override bool CanWrite { get { return false; } }
        public override long Length { get { return length; } }
        public override long Position
        {
            get { return position; }
            set { Seek(value, SeekOrigin.Begin); }
        }

        public override int Read(byte[] buffer, int offset, int count)
        {
            if (buffer == null) throw new ArgumentNullException("buffer");
            if (offset < 0 || count < 0 || offset > buffer.Length - count) throw new ArgumentOutOfRangeException();
            int bounded = (int)Math.Min((long)count, length - position);
            if (bounded == 0) return 0;
            long absolute = checked(start + position);
            // Assigning FileStream.Position even to its current position drops
            // its read buffer. Keep sequential checksum/Deflate reads buffered.
            if (file.Position != absolute) file.Position = absolute;
            int read = file.Read(buffer, offset, bounded);
            position += read;
            return read;
        }

        public override long Seek(long offset, SeekOrigin origin)
        {
            long target;
            if (origin == SeekOrigin.Begin) target = offset;
            else if (origin == SeekOrigin.Current) target = checked(position + offset);
            else if (origin == SeekOrigin.End) target = checked(length + offset);
            else throw new ArgumentException("Unknown seek origin.");
            if (target < 0 || target > length) throw new IOException("Read exceeds the installer payload boundary.");
            long absolute = checked(start + target);
            long skip = target - position;
            if (skip > 0 && skip <= ShortSkip && file.Position == checked(start + position))
            {
                byte[] scratch = skipBuffer ?? (skipBuffer = new byte[16 * 1024]);
                while (skip > 0)
                {
                    int read = file.Read(scratch, 0, (int)Math.Min(skip, scratch.Length));
                    if (read <= 0) throw new EndOfStreamException(SetupText.T("err.packageTruncated"));
                    skip -= read;
                }
                position = target;
                return position;
            }
            if (file.Position != absolute) file.Position = absolute;
            position = target;
            return position;
        }

        public override void Flush() { }
        public override void SetLength(long value) { throw new NotSupportedException(); }
        public override void Write(byte[] buffer, int offset, int count) { throw new NotSupportedException(); }
        protected override void Dispose(bool disposing)
        {
            if (disposing) file.Dispose();
            base.Dispose(disposing);
        }
    }

    internal static class InstallLocation
    {
        // Never choose a USB/removable destination just because its drive letter
        // exists. A caller's existing explicit installation remains unchanged.
        internal static string SelectDefault(string ownDirectory, bool ownSelectedExplicitly,
            string localApplicationData, bool preferredDUsable)
        {
            if (ownSelectedExplicitly) return ownDirectory;
            if (preferredDUsable) return @"D:\DeepSteam";
            return Path.Combine(localApplicationData, "Programs", "DeepSteam");
        }

        // The default folder may already hold another DeepSteam version (or files left
        // after an uninstall). Installing never overwrites it, so propose a sibling
        // folder named after this version instead of offering to start the old one.
        internal static string AvoidOtherInstall(string root, string version,
            Func<string, string> markerVersion, Func<string, bool> occupied)
        {
            string marker = markerVersion(root);
            if (marker == version || (marker == null && !occupied(root))) return root;
            string baseName = root.TrimEnd('\\') + "-" + Program.ShortVersion(version);
            for (int i = 1; i <= 9; i++)
            {
                string candidate = i == 1 ? baseName : baseName + "-" + i;
                string found = markerVersion(candidate);
                if (found == version || (found == null && !occupied(candidate))) return candidate;
            }
            return root;
        }

        internal static bool IsInstalledLauncher(string executablePath)
        {
            return String.Equals(Path.GetFileName(executablePath), "DeepSteam.exe", StringComparison.OrdinalIgnoreCase);
        }

        internal static string InitialAction(string executablePath, string requestedAction,
            bool noArguments, bool completedMarker)
        {
            return noArguments && completedMarker && IsInstalledLauncher(executablePath)
                ? "--launch" : requestedAction;
        }

        internal static bool UseOwnSelection(string action, bool ownHasMarker)
        {
            return ownHasMarker && (action == "--launch" || action == "--stop");
        }

        internal static bool IsLocalFixedStorage(DriveType type, bool ready, string format, bool removableMedia, int busType)
        {
            if (type != DriveType.Fixed || !ready || removableMedia ||
                !String.Equals(format, "NTFS", StringComparison.OrdinalIgnoreCase)) return false;
            // STORAGE_BUS_TYPE: local disk, virtual machine and Storage Spaces.
            // Unknown, USB, FireWire, SD/MMC and iSCSI are not default targets.
            return busType == 1 || busType == 2 || busType == 3 || busType == 8 ||
                busType == 10 || busType == 11 || busType == 14 || busType == 15 ||
                busType == 16 || busType == 17 || busType == 19;
        }

        internal static bool PreferredDUsable()
        {
            try
            {
                DriveInfo drive = new DriveInfo(@"D:\");
                if (drive.DriveType != DriveType.Fixed || !drive.IsReady ||
                    !String.Equals(drive.DriveFormat, "NTFS", StringComparison.OrdinalIgnoreCase)) return false;
                using (SafeFileHandle handle = OpenDevice(@"\\.\D:", 0, 3, IntPtr.Zero, 3, 0, IntPtr.Zero))
                {
                    if (handle.IsInvalid) return false;
                    // StorageDeviceProperty / PropertyStandardQuery. Only the
                    // media flag and bus type are inspected; no disk ID logged.
                    byte[] query = new byte[12];
                    byte[] descriptor = new byte[4096];
                    uint returned;
                    if (!QueryDevice(handle, 0x002D1400, query, (uint)query.Length,
                        descriptor, (uint)descriptor.Length, out returned, IntPtr.Zero) || returned < 36)
                        return false;
                    return IsLocalFixedStorage(drive.DriveType, drive.IsReady, drive.DriveFormat,
                        descriptor[10] != 0, BitConverter.ToInt32(descriptor, 28));
                }
            }
            catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
            catch (ArgumentException) { return false; }
            catch (NotSupportedException) { return false; }
            catch (System.Security.SecurityException) { return false; }
        }

        [DllImport("kernel32.dll", EntryPoint = "CreateFileW", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern SafeFileHandle OpenDevice(string name, uint access, uint share,
            IntPtr attributes, uint disposition, uint flags, IntPtr template);
        [DllImport("kernel32.dll", EntryPoint = "DeviceIoControl", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool QueryDevice(SafeFileHandle device, uint code, byte[] input,
            uint inputSize, [Out] byte[] output, uint outputSize, out uint returned, IntPtr overlapped);
    }

    // Presentation only. Installation, process ownership and data-preserving
    // uninstall paths remain independent of these lightweight native controls.
    internal static class InstallProgress
    {
        // Each percentage measures completed work in the named phase, not time.
        internal static bool TryParse(string line, out string phase, out int percent)
        {
            phase = null; percent = 0;
            Match match = Regex.Match(line ?? "", @"^(Integrity|Runtime): ([0-9]+)/([0-9]+)$");
            if (!match.Success) return false;
            long complete, total;
            if (!Int64.TryParse(match.Groups[2].Value, out complete) || !Int64.TryParse(match.Groups[3].Value, out total) ||
                total <= 0 || complete > total) return false;
            phase = match.Groups[1].Value == "Integrity" ? SetupText.T("phase.verifyingFiles") : SetupText.T("phase.configuringRuntime");
            percent = (int)((decimal)complete * 100 / total); return true;
        }
    }

    internal static class SetupTheme
    {
        // Same dark tokens as upstream/DeepTutor/web/app/deepsteam-theme.css.
        // Brand artwork retains its gold/terracotta gradient independently.
        internal static readonly Color Paper = Color.FromArgb(28, 24, 20);
        internal static readonly Color Panel = Color.FromArgb(36, 31, 26);
        internal static readonly Color Ink = Color.FromArgb(239, 229, 216);
        internal static readonly Color Muted = Color.FromArgb(166, 153, 138);
        internal static readonly Color Accent = Color.FromArgb(217, 122, 72);
        internal static readonly Color AccentInk = Paper;
        internal static readonly Color Secondary = Color.FromArgb(42, 36, 30);
        internal static readonly Color Active = Color.FromArgb(51, 43, 35);
        internal static readonly Color Destructive = Color.FromArgb(212, 74, 60);
        internal static readonly Color DestructiveInk = Color.White;
        internal static readonly Color Line = Color.FromArgb(60, 51, 41);
        // Progress ramp ends, matching desktop/starting.html (#9a5a33 to #f2b178).
        internal static readonly Color ProgressStart = Color.FromArgb(154, 90, 51);
        internal static readonly Color ProgressEnd = Color.FromArgb(242, 177, 120);
        private static readonly bool motionEnabled = ReadMotion();
        internal static bool Motion { get { return motionEnabled && !SystemInformation.HighContrast; } }
        [DllImport("user32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool SystemParametersInfo(uint action, uint parameter, out int value, uint flags);
        // SPI_GETCLIENTAREAANIMATION ("Show animations in Windows"). If it
        // cannot be read, setup stays static rather than guessing.
        private static bool ReadMotion()
        {
            try
            {
                int enabled;
                return SystemParametersInfo(0x1042, 0, out enabled, 0) && enabled != 0;
            }
            catch (DllNotFoundException) { return false; }
            catch (EntryPointNotFoundException) { return false; }
        }

        [DllImport("dwmapi.dll")]
        private static extern int DwmSetWindowAttribute(IntPtr window, int attribute, ref int value, int size);
        internal static void ApplyTitleBar(Form form)
        {
            try
            {
                int enabled = 1;
                if (DwmSetWindowAttribute(form.Handle, 20, ref enabled, sizeof(int)) != 0)
                    DwmSetWindowAttribute(form.Handle, 19, ref enabled, sizeof(int));
                int caption = ColorTranslator.ToWin32(Paper), ink = ColorTranslator.ToWin32(Ink);
                DwmSetWindowAttribute(form.Handle, 35, ref caption, sizeof(int));
                DwmSetWindowAttribute(form.Handle, 36, ref ink, sizeof(int));
            }
            catch (DllNotFoundException) { }
            catch (EntryPointNotFoundException) { }
        }

        // iOS-style motion helpers. Colour/position values approach their
        // target exponentially; scale uses a damped spring with a slight
        // overshoot on release. All motion is skipped when Windows animation
        // effects are off (SetupTheme.Motion).
        internal static Color Mix(Color from, Color to, double amount)
        {
            double t = Math.Max(0, Math.Min(1, amount));
            return Color.FromArgb((int)Math.Round(from.A + (to.A - from.A) * t), (int)Math.Round(from.R + (to.R - from.R) * t),
                (int)Math.Round(from.G + (to.G - from.G) * t), (int)Math.Round(from.B + (to.B - from.B) * t));
        }
        internal static double Approach(double current, double target, double rate)
        {
            double next = current + (target - current) * rate;
            return Math.Abs(target - next) < 0.003 ? target : next;
        }
        internal static double EaseOutCubic(double t) { t = Math.Max(0, Math.Min(1, t)); return 1 - Math.Pow(1 - t, 3); }
        internal static double EaseInOut(double t) { t = Math.Max(0, Math.Min(1, t)); return t * t * (3 - 2 * t); }

        internal static GraphicsPath Round(RectangleF bounds, float radius)
        {
            GraphicsPath path = new GraphicsPath();
            float d = Math.Min(radius * 2, Math.Min(bounds.Width, bounds.Height));
            path.AddArc(bounds.X, bounds.Y, d, d, 180, 90);
            path.AddArc(bounds.Right - d, bounds.Y, d, d, 270, 90);
            path.AddArc(bounds.Right - d, bounds.Bottom - d, d, d, 0, 90);
            path.AddArc(bounds.X, bounds.Bottom - d, d, d, 90, 90);
            path.CloseFigure();
            return path;
        }
    }

    // App-owned prompts share the same palette. No system-wide theme changes.
    internal sealed class SetupDialog : Form
    {
        internal readonly Label Heading;
        internal readonly Label Body;
        internal readonly Panel BodyViewport;
        internal SetupDialog(string message, string title, bool question)
        {
            Text = title; BackColor = SetupTheme.Paper; ForeColor = SetupTheme.Ink; SetupText.ApplyDirection(this);
            Font = new Font(SetupText.FontName, 10);
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            AutoScaleDimensions = new SizeF(96F, 96F); AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(720, 400); MinimumSize = new Size(600, 360);
            StartPosition = FormStartPosition.CenterParent; ShowInTaskbar = false;
            MinimizeBox = false; MaximizeBox = true;
            TableLayoutPanel layout = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(24), ColumnCount = 1, RowCount = 3 };
            layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            Label heading = new Label { Text = title, AutoSize = true, Dock = DockStyle.Top,
                Font = new Font(Font.FontFamily, 15, FontStyle.Bold), Margin = new Padding(0, 0, 0, 14), UseMnemonic = false };
            Panel viewport = new Panel { Dock = DockStyle.Fill, AutoScroll = true, Margin = new Padding(0, 0, 0, 18) };
            Label body = new Label { Text = message, AutoSize = true, Dock = DockStyle.Top, UseMnemonic = false };
            Heading = heading; Body = body; BodyViewport = viewport;
            viewport.Controls.Add(body);
            viewport.SizeChanged += delegate { body.MaximumSize = new Size(Math.Max(160, viewport.ClientSize.Width - SystemInformation.VerticalScrollBarWidth - 2), 0); };
            layout.SizeChanged += delegate { heading.MaximumSize = new Size(Math.Max(160, layout.ClientSize.Width - layout.Padding.Horizontal), 0); };
            FlowLayoutPanel actions = new FlowLayoutPanel { Dock = DockStyle.Fill, AutoSize = true, FlowDirection = FlowDirection.RightToLeft, WrapContents = true, Margin = Padding.Empty };
            SetupButton accept = new SetupButton { Text = question ? SetupText.T("dialog.cancelAndClose") : SetupText.T("dialog.ok"), Primary = true, Danger = question,
                DialogResult = question ? DialogResult.Yes : DialogResult.OK, MinimumSize = new Size(question ? 128 : 100, 42), Margin = Padding.Empty };
            actions.Controls.Add(accept);
            if (question)
            {
                SetupButton keep = new SetupButton { Text = SetupText.T("dialog.keepInstalling"), DialogResult = DialogResult.No, MinimumSize = new Size(128, 42), Margin = new Padding(0, 0, 12, 0) };
                actions.Controls.Add(keep); AcceptButton = keep; CancelButton = keep;
            }
            else { AcceptButton = accept; CancelButton = accept; }
            layout.Controls.Add(heading, 0, 0); layout.Controls.Add(viewport, 0, 1); layout.Controls.Add(actions, 0, 2);
            Controls.Add(layout);
            // Size from wrapped text rather than clipping a large-font heading
            // into a fixed-height message box. Long diagnostics remain scrollable.
            int bodyWidth = ClientSize.Width - layout.Padding.Horizontal - SystemInformation.VerticalScrollBarWidth - 2;
            int bodyHeight = TextRenderer.MeasureText(message, Font, new Size(bodyWidth, 0), TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix).Height;
            ClientSize = new Size(ClientSize.Width, Math.Max(400, Math.Min(660, bodyHeight + 180)));
            heading.MaximumSize = new Size(ClientSize.Width - layout.Padding.Horizontal, 0);
            body.MaximumSize = new Size(bodyWidth, 0);
            HandleCreated += delegate { SetupTheme.ApplyTitleBar(this); };
        }
        internal static DialogResult ShowQuestion(IWin32Window owner, string message, string title)
        { using (SetupDialog form = new SetupDialog(message, title, true)) return form.ShowDialog(owner); }
        internal static void ShowWarning(IWin32Window owner, string message, string title)
        { using (SetupDialog form = new SetupDialog(message, title, false)) { if (owner == null) form.ShowDialog(); else form.ShowDialog(owner); } }
    }

    /// <summary>Per-control 60 fps ticker that stops itself once settled.</summary>
    internal sealed class SetupMotion : IDisposable
    {
        private readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer { Interval = 15 };
        private readonly Func<bool> step;
        internal SetupMotion(Func<bool> stepValue)
        {
            step = stepValue;
            timer.Tick += delegate { if (!step()) timer.Stop(); };
        }
        internal void Kick() { if (!timer.Enabled) timer.Start(); }
        public void Dispose() { timer.Stop(); timer.Dispose(); }
    }

    /// <summary>Fades a top-level window in on first show, like an iOS app opening.</summary>
    internal static class SetupWindowMotion
    {
        internal static void Prepare(Form form)
        {
            if (!SetupTheme.Motion) return;
            form.Opacity = 0;
            Stopwatch clock = new Stopwatch();
            System.Windows.Forms.Timer fade = new System.Windows.Forms.Timer { Interval = 15 };
            fade.Tick += delegate
            {
                double t = clock.Elapsed.TotalMilliseconds / 280.0;
                if (form.IsDisposed || t >= 1) { fade.Stop(); fade.Dispose(); if (!form.IsDisposed) form.Opacity = 1; return; }
                form.Opacity = SetupTheme.EaseOutCubic(t);
            };
            form.Shown += delegate { clock.Start(); fade.Start(); };
            form.FormClosed += delegate { fade.Stop(); };
        }
    }

    internal sealed class SetupCard : Panel
    {
        internal SetupCard()
        {
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.UserPaint, true);
            BackColor = SetupTheme.Paper;
        }
        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            using (GraphicsPath path = SetupTheme.Round(new RectangleF(0.5F, 0.5F, Width - 1, Height - 1), 16 * e.Graphics.DpiX / 96))
            using (Pen border = new Pen(SetupTheme.Line)) e.Graphics.DrawPath(border, path);
        }
    }

    internal sealed class SetupButton : Button
    {
        internal bool Primary;
        internal bool Danger;
        private bool hovered;
        private bool pressed;
        private double hover, press, scale = 1, velocity;
        private readonly SetupMotion motion;
        internal SetupButton()
        {
            motion = new SetupMotion(Step);
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
            FlatStyle = FlatStyle.Flat;
            FlatAppearance.BorderSize = 0;
            Cursor = Cursors.Hand;
            AutoSize = true;
            AutoSizeMode = AutoSizeMode.GrowAndShrink;
            Padding = new Padding(15, 9, 15, 9);
            UseVisualStyleBackColor = false;
        }
        protected override void OnMouseEnter(EventArgs e) { hovered = true; Animate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { hovered = pressed = false; Animate(); base.OnMouseLeave(e); }
        protected override void OnMouseDown(MouseEventArgs e) { pressed = true; Animate(); base.OnMouseDown(e); }
        protected override void OnMouseUp(MouseEventArgs e) { pressed = false; Animate(); base.OnMouseUp(e); }
        private void Animate()
        {
            if (!SetupTheme.Motion) { hover = hovered ? 1 : 0; press = pressed ? 1 : 0; scale = pressed ? 0.965 : 1; velocity = 0; Invalidate(); return; }
            motion.Kick();
        }
        private bool Step()
        {
            hover = SetupTheme.Approach(hover, hovered ? 1 : 0, 0.22);
            press = SetupTheme.Approach(press, pressed ? 1 : 0, pressed ? 0.55 : 0.2);
            // Damped spring: a quick dip on press, a soft overshoot on release.
            double target = pressed ? 0.965 : 1;
            velocity = (velocity + (target - scale) * 0.3) * 0.62;
            scale += velocity;
            bool springing = Math.Abs(velocity) > 0.0002 || Math.Abs(target - scale) > 0.0002;
            if (!springing) { scale = target; velocity = 0; }
            Invalidate();
            return springing || hover != (hovered ? 1 : 0) || press != (pressed ? 1 : 0);
        }
        protected override void Dispose(bool disposing) { if (disposing) motion.Dispose(); base.Dispose(disposing); }
        protected override void OnGotFocus(EventArgs e) { Invalidate(); base.OnGotFocus(e); }
        protected override void OnLostFocus(EventArgs e) { Invalidate(); base.OnLostFocus(e); }
        protected override void OnPaint(PaintEventArgs e)
        {
            e.Graphics.Clear(Parent == null ? SetupTheme.Paper : Parent.BackColor);
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            Color baseFill = Primary ? (Danger ? SetupTheme.Destructive : SetupTheme.Accent) : SetupTheme.Secondary;
            Color fill = baseFill;
            if (!Enabled) fill = SetupTheme.Mix(baseFill, Parent == null ? SetupTheme.Paper : Parent.BackColor, 0.5);
            else
            {
                // Match the web buttons' 95% hover / 90% pressed brightness.
                fill = SetupTheme.Mix(fill, Primary ? SetupTheme.Mix(baseFill, Color.Black, 0.05) : SetupTheme.Secondary, hover);
                fill = SetupTheme.Mix(fill, Primary ? SetupTheme.Mix(baseFill, Color.Black, 0.10) : SetupTheme.Active, press);
            }
            // The rounded pill springs; the label stays crisp (GDI text ignores transforms).
            float s = Enabled ? (float)scale : 1F;
            float inset = (1 - s) / 2;
            RectangleF pill = new RectangleF(0.5F + Width * inset, 0.5F + Height * inset, (Width - 1) * s, (Height - 1) * s);
            using (GraphicsPath path = SetupTheme.Round(pill, 9 * e.Graphics.DpiX / 96))
            using (Brush brush = new SolidBrush(fill))
            using (Pen pen = new Pen(Primary && Enabled ? fill : SetupTheme.Line))
            { e.Graphics.FillPath(brush, path); e.Graphics.DrawPath(pen, path); }
            Color text = Primary ? (Danger ? SetupTheme.DestructiveInk : SetupTheme.AccentInk) : SetupTheme.Ink;
            if (!Enabled) text = SetupTheme.Mix(text, Parent == null ? SetupTheme.Paper : Parent.BackColor, 0.5);
            TextRenderer.DrawText(e.Graphics, Text, Font, ClientRectangle, text, SetupText.Flags(TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine));
            if (Focused && ShowFocusCues) ControlPaint.DrawFocusRectangle(e.Graphics, Rectangle.Inflate(ClientRectangle, -6, -6), text, fill);
        }
    }

    internal sealed class SetupProgress : Control
    {
        private int value;
        private double shown;
        private ProgressBarStyle style;
        private readonly SetupMotion motion;
        internal double Phase;
        internal bool Failed;
        // While work runs, a soft highlight travels along the filled part. It is
        // drawn only when the owner's frame timer repaints; the bar itself never
        // starts a timer for it.
        internal bool Busy;
        internal int Value
        {
            get { return value; }
            set
            {
                this.value = value;
                // Forward progress glides; a reset, a hidden window or a
                // non-animated system snaps.
                Form owner = FindForm();
                bool hidden = owner != null && owner.WindowState == FormWindowState.Minimized;
                if (!SetupTheme.Motion || hidden || value < shown || style == ProgressBarStyle.Marquee) { shown = value; Invalidate(); }
                else motion.Kick();
            }
        }
        internal ProgressBarStyle Style { get { return style; } set { style = value; Invalidate(); } }
        // Shows the current value at once (used by the offscreen preview).
        internal void Snap() { shown = value; Invalidate(); }
        private bool Step() { shown = SetupTheme.Approach(shown, value, 0.14); Invalidate(); return shown != value; }
        protected override void Dispose(bool disposing) { if (disposing) motion.Dispose(); base.Dispose(disposing); }
        internal SetupProgress()
        {
            motion = new SetupMotion(Step);
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
            AccessibleName = SetupText.T("a11y.progress");
            AccessibleRole = AccessibleRole.ProgressBar;
        }
        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            RectangleF track = new RectangleF(0, 0, Math.Max(1, Width), Math.Max(1, Height));
            using (GraphicsPath path = SetupTheme.Round(track, Height / 2F))
            using (Brush brush = new SolidBrush(SetupTheme.Line))
            {
                e.Graphics.FillPath(brush, path);
                e.Graphics.SetClip(path);
                float left = 0, width = (float)(Width * shown / 100.0);
                if (style == ProgressBarStyle.Marquee)
                {
                    width = Width * 0.30F;
                    left = SetupTheme.Motion ? (float)((Math.Sin(Phase * 1.45 - Math.PI / 2) + 1) / 2 * (Width - width)) : (Width - width) / 2;
                }
                if (width > 0)
                {
                    RectangleF area = new RectangleF(left, 0, Math.Max(1, width), Height);
                    using (GraphicsPath bar = SetupTheme.Round(area, Height / 2F))
                    {
                        if (Failed)
                            using (Brush failed = new SolidBrush(SetupTheme.Destructive)) e.Graphics.FillPath(failed, bar);
                        else
                        {
                            // Same warm ramp as the startup page: deep copper into
                            // the accent, warming toward gold at the leading edge.
                            RectangleF ramp = new RectangleF(area.X - 1, 0, area.Width + 2, Math.Max(1, Height));
                            using (LinearGradientBrush fill = new LinearGradientBrush(ramp, SetupTheme.ProgressStart, SetupTheme.ProgressEnd, LinearGradientMode.Horizontal))
                            {
                                ColorBlend blend = new ColorBlend(3);
                                blend.Colors = new Color[] { SetupTheme.ProgressStart, SetupTheme.Accent, SetupTheme.ProgressEnd };
                                blend.Positions = new float[] { 0F, 0.62F, 1F };
                                fill.InterpolationColors = blend;
                                e.Graphics.FillPath(fill, bar);
                            }
                            if (Busy && SetupTheme.Motion && style != ProgressBarStyle.Marquee && width > Height * 4)
                                PaintSheen(e.Graphics, bar, area);
                        }
                    }
                }
                e.Graphics.ResetClip();
            }
        }
        private void PaintSheen(Graphics g, GraphicsPath bar, RectangleF area)
        {
            // A narrow light band crosses the filled part every 1.8 seconds.
            float band = Math.Max(Height * 8F, 56F * g.DpiX / 96F);
            double cycle = (Phase % 1.8) / 1.8;
            float x = area.X - band + (float)(SetupTheme.EaseInOut(cycle) * (area.Width + band * 2));
            RectangleF light = new RectangleF(x, 0, band, Math.Max(1, Height));
            using (LinearGradientBrush brush = new LinearGradientBrush(light, Color.FromArgb(0, 255, 236, 210), Color.FromArgb(0, 255, 236, 210), LinearGradientMode.Horizontal))
            {
                ColorBlend blend = new ColorBlend(3);
                blend.Colors = new Color[] { Color.FromArgb(0, 255, 236, 210), Color.FromArgb(92, 255, 236, 210), Color.FromArgb(0, 255, 236, 210) };
                blend.Positions = new float[] { 0F, 0.5F, 1F };
                brush.InterpolationColors = blend;
                using (Region previous = g.Clip)
                {
                    g.SetClip(bar, CombineMode.Intersect);
                    g.FillRectangle(brush, light);
                    g.Clip = previous;
                }
            }
        }
    }

    internal sealed class SetupCheckBox : CheckBox
    {
        private double check = -1;
        private readonly SetupMotion motion;
        internal SetupCheckBox()
        {
            motion = new SetupMotion(Step);
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
            Cursor = Cursors.Hand;
            UseVisualStyleBackColor = false;
        }
        public override Size GetPreferredSize(Size proposedSize)
        {
            Size text = TextRenderer.MeasureText(Text, Font);
            // The uninstall option uses a separate accessible text label. An
            // empty caption must still reserve space for its painted checkbox.
            int lineHeight = Math.Max(text.Height, TextRenderer.MeasureText("Mg", Font).Height);
            return new Size(text.Width + lineHeight + (int)Math.Ceiling(lineHeight * 0.55), lineHeight + 6);
        }
        protected override void OnCheckedChanged(EventArgs e)
        {
            if (!SetupTheme.Motion || check < 0) { check = Checked ? 1 : 0; Invalidate(); }
            else motion.Kick();
            base.OnCheckedChanged(e);
        }
        private bool Step() { check = SetupTheme.Approach(check, Checked ? 1 : 0, 0.2); Invalidate(); return check != (Checked ? 1 : 0); }
        protected override void Dispose(bool disposing) { if (disposing) motion.Dispose(); base.Dispose(disposing); }
        protected override void OnGotFocus(EventArgs e) { Invalidate(); base.OnGotFocus(e); }
        protected override void OnLostFocus(EventArgs e) { Invalidate(); base.OnLostFocus(e); }
        protected override void OnPaint(PaintEventArgs e)
        {
            e.Graphics.Clear(Parent == null ? SetupTheme.Panel : Parent.BackColor);
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            float scale = e.Graphics.DpiX / 96;
            float size = Math.Min(16 * scale, Height - 4);
            if (check < 0) check = Checked ? 1 : 0;
            double amount = Enabled ? check : 0;
            // A small pop while the state changes, settling back to full size.
            float pop = 1 + 0.12F * (float)Math.Sin(Math.PI * check);
            float drawn = size * pop;
            RectangleF box = new RectangleF(0.5F + (size - drawn) / 2, (Height - drawn) / 2, drawn, drawn);
            using (GraphicsPath path = SetupTheme.Round(box, 4 * scale))
            using (Brush fill = new SolidBrush(SetupTheme.Mix(SetupTheme.Paper, SetupTheme.Accent, amount)))
            using (Pen border = new Pen(SetupTheme.Mix(SetupTheme.Line, SetupTheme.Accent, amount)))
            {
                e.Graphics.FillPath(fill, path);
                e.Graphics.DrawPath(border, path);
            }
            if (check > 0.02)
            {
                using (Pen tick = new Pen(Enabled ? SetupTheme.Paper : SetupTheme.Muted, 1.8F * scale))
                {
                    tick.StartCap = tick.EndCap = LineCap.Round;
                    PointF a = new PointF(box.X + drawn * 0.24F, box.Y + drawn * 0.52F), b = new PointF(box.X + drawn * 0.44F, box.Y + drawn * 0.71F), c = new PointF(box.X + drawn * 0.78F, box.Y + drawn * 0.3F);
                    // The tick draws itself: short stroke first, then the long one.
                    float first = (float)Math.Min(1, check / 0.4), second = (float)Math.Max(0, (check - 0.4) / 0.6);
                    PointF midpoint = new PointF(a.X + (b.X - a.X) * first, a.Y + (b.Y - a.Y) * first);
                    if (second <= 0) e.Graphics.DrawLine(tick, a, midpoint);
                    else e.Graphics.DrawLines(tick, new PointF[] { a, b, new PointF(b.X + (c.X - b.X) * second, b.Y + (c.Y - b.Y) * second) });
                }
            }
            Rectangle text = new Rectangle((int)(size + 8 * scale), 0, Math.Max(0, Width - (int)(size + 8 * scale)), Height);
            TextRenderer.DrawText(e.Graphics, Text, Font, text, Enabled ? SetupTheme.Ink : SetupTheme.Muted, SetupText.Flags(TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine));
            if (Focused && ShowFocusCues) ControlPaint.DrawFocusRectangle(e.Graphics, text);
        }
    }

    internal sealed class SetupHero : Control
    {
        // DeepSteam 2026-10-16 mark: the phyllotaxis dot mark replaces the orbit rings.
        // It blooms out of its center point on open. While setup works the whole
        // field turns as one rigid body: the divergence angle never changes, so
        // the dots stay separate dots and never line up into arms.
        // During installation the dots light up from the centre outward in
        // step with measured progress.
        internal double Phase;
        internal bool Busy;
        // Overall installation progress 0..1, or below 0 when no install runs.
        internal double Progress = -1;
        // Uninstall: Progress falls from 1 to 0 and the dots go out from the rim
        // inwards, until only the light in the centre is left.
        internal bool Draining;
        // 0 at rest, 1 at full turning speed; eases the turn in and out.
        private double activity;
        private double turn;
        private double paintedPhase = -1;
        private double lit = -1;
        private double finish;
        private const int Dots = 170;
        private const double Golden = 137.50776405;
        private const double DegreesPerSecond = 45;
        private readonly Font eyebrowFont = new Font("Segoe UI", 8.5F, FontStyle.Bold);
        private readonly Font wordmarkFont = new Font("Georgia", 34F, FontStyle.Regular);
        private readonly Font taglineFont = new Font(SetupText.FontName, 11F);
        private readonly SolidBrush dotBrush = new SolidBrush(Color.Transparent);
        internal bool Settled
        {
            get
            {
                bool progressSettled = Progress < 0 ? lit < 0 : Math.Abs(lit - Progress) < 0.002 && (Draining || Progress < 1 || finish >= 1);
                return activity <= 0.0001 && progressSettled && (!SetupTheme.Motion || Phase >= 1.9);
            }
        }
        internal SetupHero()
        {
            SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
            AccessibleName = SetupText.T("a11y.logo");
        }
        protected override void Dispose(bool disposing)
        {
            if (disposing) { eyebrowFont.Dispose(); wordmarkFont.Dispose(); taglineFont.Dispose(); dotBrush.Dispose(); }
            base.Dispose(disposing);
        }
        private float paintedScale;
        // Frame updates repaint only the mark, never the wordmark text beside it.
        internal void InvalidateMark()
        {
            float scale = paintedScale;
            if (scale <= 0) { Invalidate(); return; }
            if (Width < 530 * scale) return;
            int reach = (int)Math.Ceiling(60 * scale * 1.35F) + 2;
            int cx = (int)(Width - 92 * scale), cy = (int)(64 * scale);
            Invalidate(new Rectangle(cx - reach, Math.Max(0, cy - reach), reach * 2, reach * 2));
        }
        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            Graphics g = e.Graphics;
            float scale = g.DpiX / 96F;
            paintedScale = scale;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            TextRenderer.DrawText(g, "D E E P S T E A M   /   D E S K T O P", eyebrowFont, new Point(0, (int)(5 * scale)), SetupTheme.Muted);
            TextRenderer.DrawText(g, "DeepSteam", wordmarkFont, new Point(-3, (int)(24 * scale)), SetupTheme.Ink);
            TextRenderer.DrawText(g, SetupText.T("brand.tagline"), taglineFont, new Point(0, (int)(89 * scale)), SetupTheme.Muted, SetupText.Flags(TextFormatFlags.Default));
            if (Width < 530 * scale) return;
            bool motion = SetupTheme.Motion;
            activity = motion ? SetupTheme.Approach(activity, Busy ? 1 : 0, 0.035) : 0;
            // The turn advances by elapsed time, not by paint count. A long gap
            // (minimized window) counts as one short step, so the mark never jumps.
            double sincePaint = paintedPhase < 0 ? 0 : Math.Max(0, Math.Min(0.1, Phase - paintedPhase));
            paintedPhase = Phase;
            turn = (turn + activity * DegreesPerSecond * sincePaint) % 360;
            // Lit share follows measured progress with easing; without motion it
            // jumps straight to the measured value.
            if (Progress < 0) lit = -1;
            else if (!motion || lit < 0 || (Progress < lit && !Draining)) lit = Progress;
            else lit = SetupTheme.Approach(lit, Progress, 0.06);
            finish = !Draining && lit >= 0.999 && Progress >= 1 ? (motion ? SetupTheme.Approach(finish, 1, 0.05) : 1) : 0;
            double bloom = motion ? SetupTheme.EaseOutCubic(Phase / 1.8) : 1;
            float spin = (float)(-90 * (1 - bloom) + turn);
            float cx = Width - 92 * scale, cy = 64 * scale, radius = 60 * scale;
            g.TranslateTransform(cx, cy);
            using (GraphicsPath haloPath = new GraphicsPath())
            {
                float h = radius * 1.25F;
                haloPath.AddEllipse(-h, -h, 2 * h, 2 * h);
                using (PathGradientBrush halo = new PathGradientBrush(haloPath))
                {
                    // The halo warms as the install advances and swells once at completion.
                    double warmth = lit < 0 ? 0 : Draining ? 0.5 * (lit - 1) : 0.35 * lit + 0.45 * Math.Sin(Math.PI * finish);
                    halo.CenterColor = Color.FromArgb((int)Math.Min(255, 70 * bloom * (1 + warmth)), 242, 178, 106);
                    halo.SurroundColors = new[] { Color.FromArgb(0, 224, 122, 69) };
                    halo.FocusScales = new PointF(0.05F, 0.05F);
                    g.FillEllipse(halo, -h, -h, 2 * h, 2 * h);
                }
            }
            g.RotateTransform(spin);
            Color inner = Color.FromArgb(255, 241, 214), outer = Color.FromArgb(110, 67, 48), spark = Color.FromArgb(255, 236, 200);
            float step = (float)(radius / Math.Sqrt(Dots));
            for (int k = Dots; k >= 1; k--)
            {
                double t = (double)k / Dots;
                double angle = k * Golden * Math.PI / 180.0;
                float r = (float)(step * Math.Sqrt(k) * bloom);
                float size = (float)((1.3 + 2.4 * Math.Sqrt(t)) * scale * (0.4 + 0.6 * bloom));
                Color c = t < 0.45 ? SetupTheme.Mix(inner, SetupTheme.Accent, t / 0.45) : SetupTheme.Mix(SetupTheme.Accent, outer, (t - 0.45) / 0.55);
                double alphaShare = Math.Min(1, (1 - t) / 0.22 + 0.15) * Math.Min(1, bloom * 1.6);
                if (lit >= 0)
                {
                    // Dots inside the lit share glow warmer; the frontier dots get
                    // a soft spark; dots still ahead rest at reduced strength.
                    double edge = (lit * 1.06 - t) / 0.06;
                    double on = Math.Max(0, Math.Min(1, edge));
                    double frontier = Math.Max(0, 1 - Math.Abs(edge - 0.5) * 1.6);
                    // Lit dots return to the mark's own colours, so a finished
                    // install ends on the familiar mark after a brief swell.
                    c = SetupTheme.Mix(c, spark, 0.5 * frontier + 0.3 * Math.Sin(Math.PI * finish));
                    size *= (float)(1 + 0.22 * frontier);
                    double rest = Draining ? 0.07 : 0.38;
                    alphaShare *= rest + (1 - rest) * Math.Max(on, frontier);
                }
                // One broad side of the field is brighter and turns with it, so the
                // rotation reads clearly on an otherwise even pattern.
                double side = 0.5 + 0.5 * Math.Cos(angle);
                double sheen = activity * side * side;
                c = SetupTheme.Mix(c, spark, 0.45 * sheen);
                size *= (float)(1 + 0.25 * sheen);
                alphaShare = Math.Min(1, alphaShare * (1 + 0.5 * sheen));
                int alpha = (int)(255 * alphaShare);
                dotBrush.Color = Color.FromArgb(Math.Max(0, Math.Min(255, alpha)), c);
                g.FillEllipse(dotBrush, (float)Math.Cos(angle) * r - size / 2, (float)Math.Sin(angle) * r - size / 2, size, size);
            }
            g.ResetTransform();
            g.TranslateTransform(cx, cy);
            float pulse = (float)(1 + activity * 0.18 * Math.Sin(Phase * 2.2) + 0.25 * Math.Sin(Math.PI * finish));
            using (GraphicsPath corePath = new GraphicsPath())
            {
                float glow = 13 * scale * pulse;
                corePath.AddEllipse(-glow, -glow, 2 * glow, 2 * glow);
                using (PathGradientBrush core = new PathGradientBrush(corePath))
                {
                    core.CenterColor = Color.FromArgb(235, 255, 248, 234);
                    core.SurroundColors = new[] { Color.FromArgb(0, 242, 178, 106) };
                    g.FillEllipse(core, -glow, -glow, 2 * glow, 2 * glow);
                }
            }
            dotBrush.Color = Color.FromArgb(255, 255, 250, 240);
            g.FillEllipse(dotBrush, -2.6F * scale * pulse, -2.6F * scale * pulse, 5.2F * scale * pulse, 5.2F * scale * pulse);
            g.ResetTransform();
        }
    }

    internal sealed class InstallerForm : Form
    {
        private readonly TextBox directory = new TextBox();
        private readonly Button browse = new SetupButton();
        private readonly Button install = new SetupButton();
        private readonly Button start = new SetupButton();
        private readonly Button stop = new SetupButton();
        private readonly Button cancel = new SetupButton();
        private readonly CheckBox shortcuts = new SetupCheckBox();
        private readonly CheckBox openAfter = new SetupCheckBox();
        private readonly Label state = new Label();
        private readonly TextBox output = new TextBox();
        private readonly SetupProgress progress = new SetupProgress();
        private readonly SetupHero hero = new SetupHero();
        private readonly Label tip = new Label();
        private readonly Label phaseLabel = new Label();
        private readonly Label progressValue = new Label();
        private readonly LinkLabel details = new LinkLabel();
        private readonly LinkLabel copyLog = new LinkLabel();
        private readonly Panel detailsPanel = new Panel();
        private readonly System.Windows.Forms.Timer animation = new System.Windows.Forms.Timer();
        private readonly Stopwatch motionClock = new Stopwatch();
        // Text fades use their own clock: motionClock restarts per operation.
        private readonly Stopwatch fadeClock = Stopwatch.StartNew();
        private readonly List<TextFade> fades = new List<TextFade>();
        private double idleSince;
        // Install phases as shares of the whole run, used only for the mark's
        // fill: payload check, extraction, file check, runtime setup, finishing.
        private static readonly double[] StageStart = { 0, 0.10, 0.55, 0.72, 0.97, 1 };
        private readonly string[] tips = { SetupText.T("tip.1"), SetupText.T("tip.2"), SetupText.T("tip.3"), SetupText.T("tip.4") };
        private int tipIndex = -1;
        private readonly BackgroundWorker worker = new BackgroundWorker();
        private readonly string startupAction;
        private volatile bool cancelled;
        private bool busy;
        private string otherInstallNotice;
        private bool installing;
        private bool closeAfterCancel;
        private bool requestedLaunch;
        private readonly object processLock = new object();
        private KillJob activeJob;
        private string operationRoot;

        internal InstallerForm(string action)
        {
            SuspendLayout();
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            startupAction = action;
            SetupWindowMotion.Prepare(this);
            Text = SetupText.T("setup.windowTitle");
            SetupText.ApplyDirection(this);
            StartPosition = FormStartPosition.CenterScreen;
            AutoScaleDimensions = new SizeF(96F, 96F);
            AutoScaleMode = AutoScaleMode.Dpi;
            Font = new Font(SetupText.FontName, 9.5F);
            BackColor = SetupTheme.Paper;
            ForeColor = SetupTheme.Ink;
            ClientSize = new Size(868, 700);
            MinimumSize = new Size(800, 670);
            DoubleBuffered = true;

            Panel viewport = new Panel();
            viewport.Dock = DockStyle.Fill;
            viewport.AutoScroll = true;
            Controls.Add(viewport);
            TableLayoutPanel layout = new TableLayoutPanel();
            layout.Dock = DockStyle.Top;
            layout.AutoSize = true;
            layout.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            layout.Padding = new Padding(32, 20, 32, 18);
            layout.Margin = Padding.Empty;
            layout.ColumnCount = 1;
            layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            for (int i = 0; i < 6; i++) layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            viewport.Controls.Add(layout);
            hero.Dock = DockStyle.Top;
            hero.Height = 140;
            hero.Margin = new Padding(0, 0, 0, 10);
            layout.Controls.Add(hero, 0, 0);

            SetupCard setup = new SetupCard();
            setup.BackColor = SetupTheme.Panel;
            setup.Dock = DockStyle.Top;
            setup.AutoSize = true;
            setup.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            setup.Padding = new Padding(23, 20, 23, 21);
            setup.Margin = new Padding(0, 0, 0, 18);
            TableLayoutPanel settings = new TableLayoutPanel();
            settings.Dock = DockStyle.Top;
            settings.AutoSize = true;
            settings.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            settings.ColumnCount = 1;
            settings.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            settings.Margin = Padding.Empty;
            settings.BackColor = SetupTheme.Panel;
            for (int i = 0; i < 4; i++) settings.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            setup.Controls.Add(settings);
            Label directoryLabel = MakeLabel(SetupText.T("setup.locationHeading"), 12F, true);
            directoryLabel.Margin = new Padding(0, 0, 0, 7);
            settings.Controls.Add(directoryLabel, 0, 0);
            Label directoryHint = MakeLabel(SetupText.T("setup.locationHint"), 9F, false);
            directoryHint.ForeColor = SetupTheme.Muted;
            directoryHint.Margin = new Padding(0, 0, 0, 12);
            settings.Controls.Add(directoryHint, 0, 1);

            TableLayoutPanel folderRow = new TableLayoutPanel();
            folderRow.Dock = DockStyle.Top;
            folderRow.AutoSize = true;
            folderRow.ColumnCount = 2;
            folderRow.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            folderRow.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            folderRow.Margin = new Padding(0, 0, 0, 14);
            Panel input = new SetupCard();
            input.Dock = DockStyle.Fill;
            input.Height = 44;
            input.Padding = new Padding(13, 11, 13, 10);
            input.Margin = new Padding(0, 0, 10, 0);
            directory.Anchor = AnchorStyles.Left | AnchorStyles.Right;
            directory.Dock = DockStyle.Top;
            directory.BorderStyle = BorderStyle.None;
            directory.BackColor = SetupTheme.Paper;
            directory.ForeColor = SetupTheme.Ink;
            directory.AccessibleName = SetupText.T("a11y.location");
            directory.Text = DefaultRoot();
            directory.TextChanged += delegate { UpdateButtons(); };
            input.Controls.Add(directory);
            ConfigureButton(browse, SetupText.T("setup.browse"), 108);
            browse.Margin = Padding.Empty;
            browse.Click += delegate { ChooseFolder(); };
            folderRow.Controls.Add(input, 0, 0);
            folderRow.Controls.Add(browse, 1, 0);
            settings.Controls.Add(folderRow, 0, 2);

            FlowLayoutPanel options = new FlowLayoutPanel();
            options.Dock = DockStyle.Top;
            options.AutoSize = true;
            options.Margin = Padding.Empty;
            options.BackColor = SetupTheme.Panel;
            shortcuts.Text = SetupText.T("setup.shortcuts");
            shortcuts.Checked = true;
            shortcuts.AutoSize = true;
            shortcuts.Margin = new Padding(0, 0, 24, 0);
            openAfter.Text = SetupText.T("setup.openAfter");
            openAfter.Checked = true;
            openAfter.AutoSize = true;
            openAfter.Margin = Padding.Empty;
            options.Controls.Add(shortcuts);
            options.Controls.Add(openAfter);
            settings.Controls.Add(options, 0, 3);
            layout.Controls.Add(setup, 0, 1);

            FlowLayoutPanel buttons = new FlowLayoutPanel();
            buttons.Dock = DockStyle.Top;
            buttons.AutoSize = true;
            buttons.Margin = new Padding(0, 0, 0, 20);
            ConfigureButton(install, SetupText.T("setup.install"), 152);
            ((SetupButton)install).Primary = true;
            ConfigureButton(start, SetupText.T("setup.open"), 106);
            ConfigureButton(stop, SetupText.T("setup.stop"), 106);
            ConfigureButton(cancel, SetupText.T("setup.cancel"), 106);
            install.Click += delegate { BeginInstall(); };
            start.Click += delegate { BeginService(false); };
            stop.Click += delegate { BeginService(true); };
            cancel.Click += delegate { CancelInstall(); };
            buttons.Controls.AddRange(new Control[] { install, start, stop, cancel });
            layout.Controls.Add(buttons, 0, 2);

            SetupCard statusCard = new SetupCard();
            statusCard.BackColor = SetupTheme.Panel;
            statusCard.Dock = DockStyle.Top;
            statusCard.AutoSize = true;
            statusCard.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            statusCard.Padding = new Padding(23, 18, 23, 18);
            statusCard.Margin = new Padding(0, 0, 0, 12);
            TableLayoutPanel statusLayout = new TableLayoutPanel();
            statusLayout.Dock = DockStyle.Top;
            statusLayout.AutoSize = true;
            statusLayout.BackColor = SetupTheme.Panel;
            statusLayout.ColumnCount = 2;
            statusLayout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            statusLayout.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            for (int i = 0; i < 4; i++) statusLayout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            phaseLabel.Text = SetupText.T("phase.ready");
            phaseLabel.Font = new Font(Font, FontStyle.Bold);
            phaseLabel.AutoSize = true;
            phaseLabel.Margin = new Padding(0, 0, 0, 7);
            progressValue.AutoSize = true;
            progressValue.ForeColor = SetupTheme.Muted;
            progressValue.Margin = Padding.Empty;
            statusLayout.Controls.Add(phaseLabel, 0, 0);
            statusLayout.Controls.Add(progressValue, 1, 0);
            state.Text = SetupText.T("state.initial");
            state.AutoSize = true;
            state.Dock = DockStyle.Top;
            state.ForeColor = SetupTheme.Muted;
            state.Margin = new Padding(0, 0, 0, 15);
            statusLayout.Controls.Add(state, 0, 1);
            statusLayout.SetColumnSpan(state, 2);
            progress.Dock = DockStyle.Top;
            progress.Height = 6;
            progress.Margin = new Padding(0, 0, 0, 14);
            statusLayout.Controls.Add(progress, 0, 2);
            statusLayout.SetColumnSpan(progress, 2);
            tip.Text = tips[0];
            tip.AutoSize = true;
            tip.ForeColor = SetupTheme.Muted;
            tip.Font = new Font(SetupText.FontName, 9F);
            tip.Margin = Padding.Empty;
            statusLayout.Controls.Add(tip, 0, 3);
            statusLayout.SetColumnSpan(tip, 2);
            statusCard.Controls.Add(statusLayout);
            layout.Controls.Add(statusCard, 0, 3);
            statusLayout.SizeChanged += delegate
            {
                int max = Math.Max(80, statusLayout.ClientSize.Width);
                state.MaximumSize = new Size(max, 0);
                tip.MaximumSize = new Size(max, 0);
            };

            TableLayoutPanel diagnostics = new TableLayoutPanel();
            diagnostics.Dock = DockStyle.Top;
            diagnostics.AutoSize = true;
            diagnostics.ColumnCount = 2;
            diagnostics.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            diagnostics.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            diagnostics.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            diagnostics.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            diagnostics.Margin = Padding.Empty;
            details.Text = SetupText.T("details.show");
            details.AutoSize = true;
            details.LinkColor = details.ActiveLinkColor = SetupTheme.Muted;
            details.LinkBehavior = LinkBehavior.HoverUnderline;
            details.Margin = new Padding(0, 2, 0, 8);
            details.LinkClicked += delegate { SetDetails(!detailsPanel.Visible); };
            copyLog.Text = SetupText.T("details.copy");
            copyLog.AutoSize = true;
            copyLog.Visible = false;
            copyLog.LinkColor = copyLog.ActiveLinkColor = SetupTheme.Muted;
            copyLog.LinkBehavior = LinkBehavior.HoverUnderline;
            copyLog.LinkClicked += delegate { try { if (output.TextLength > 0) Clipboard.SetText(output.Text); } catch (ExternalException) { state.Text = SetupText.T("details.copyFailed"); } };
            diagnostics.Controls.Add(details, 0, 0);
            diagnostics.Controls.Add(copyLog, 1, 0);
            detailsPanel.Dock = DockStyle.Top;
            detailsPanel.Height = 154;
            detailsPanel.Visible = false;
            detailsPanel.Padding = new Padding(12);
            detailsPanel.BackColor = SetupTheme.Panel;
            output.Multiline = true;
            output.ReadOnly = true;
            output.ScrollBars = ScrollBars.Vertical;
            output.Dock = DockStyle.Fill;
            output.BorderStyle = BorderStyle.None;
            output.BackColor = SetupTheme.Panel;
            output.ForeColor = SetupTheme.Ink;
            output.Font = new Font(SetupText.FontName, 8.5F);
            output.AccessibleName = SetupText.T("a11y.details");
            detailsPanel.Controls.Add(output);
            diagnostics.Controls.Add(detailsPanel, 0, 1);
            diagnostics.SetColumnSpan(detailsPanel, 2);
            layout.Controls.Add(diagnostics, 0, 4);
            Label version = MakeLabel("WINDOWS  ·  " + Program.DisplayVersion(Path.GetDirectoryName(Application.ExecutablePath)), 8F, false);
            version.ForeColor = SetupTheme.Muted;
            version.Margin = new Padding(0, 16, 0, 0);
            layout.Controls.Add(version, 0, 5);

            animation.Interval = 16;
            animation.Tick += delegate
            {
                // Painting only: the worker thread never waits for a frame.
                if (!Visible || WindowState == FormWindowState.Minimized) { PauseAnimation(); return; }
                double elapsed = motionClock.Elapsed.TotalSeconds;
                bool fading = false;
                if (SetupTheme.Motion)
                {
                    hero.Phase = progress.Phase = elapsed;
                    hero.Busy = busy;
                    hero.InvalidateMark();
                    progress.Busy = busy;
                    if (progress.Style == ProgressBarStyle.Marquee || busy) progress.Invalidate();
                    int next = (int)(elapsed / 4.2) % tips.Length;
                    if (busy && next != tipIndex) { tipIndex = next; tip.Text = tips[next]; }
                    double now = fadeClock.Elapsed.TotalSeconds;
                    foreach (TextFade fade in fades) fading |= fade.Step(now);
                }
                if (!busy && progress.Busy) { progress.Busy = false; progress.Invalidate(); }
                // Idle: stop once everything has settled, and in any case a few
                // seconds after work ended (fades snap to their final colour).
                if (!busy && ((elapsed > 2.4 && hero.Settled && !fading) || fadeClock.Elapsed.TotalSeconds - idleSince > 8)) PauseAnimation();
            };
            fades.Add(new TextFade(phaseLabel, this));
            fades.Add(new TextFade(state, this));
            fades.Add(new TextFade(tip, this));
            // A minimized window costs nothing: the frame timer stops and resumes
            // only when the window is restored.
            Resize += delegate { if (WindowState == FormWindowState.Minimized) PauseAnimation(); else ResumeAnimation(); };
            FormClosed += delegate { animation.Stop(); animation.Dispose(); };
            worker.WorkerSupportsCancellation = true;
            worker.DoWork += DoWork;
            worker.RunWorkerCompleted += Completed;
            FormClosing += ClosingForm;
            Shown += delegate
            {
                ApplyDarkTitleBar();
                Rectangle work = Screen.FromControl(this).WorkingArea;
                int safeWidth = Math.Max(340, work.Width - 64), safeHeight = Math.Max(420, work.Height - 64);
                MinimumSize = new Size(Math.Min(MinimumSize.Width, safeWidth), Math.Min(MinimumSize.Height, safeHeight));
                Size = new Size(Math.Min(Width, safeWidth), Math.Min(Height, safeHeight));
                Location = new Point(work.Left + (work.Width - Width) / 2, work.Top + (work.Height - Height) / 2);
                motionClock.Start();
                ResumeAnimation();
                UpdateButtons();
                if (IsComplete(directory.Text)) { phaseLabel.Text = SetupText.T("phase.installed"); state.Text = SetupText.T("state.installed"); }
                else if (otherInstallNotice != null) state.Text = otherInstallNotice;
                if (startupAction == "--launch") BeginService(false);
                else if (startupAction == "--stop") BeginService(true);
            };
            UpdateButtons();
            ResumeLayout(true);
        }

        internal void ResumeAnimation()
        {
            if (!SetupTheme.Motion || IsDisposed || !Visible || WindowState == FormWindowState.Minimized) return;
            // Installation frames run at about 30 fps; the opening bloom and
            // the final settle use the full 60 fps.
            int interval = busy ? 33 : 16;
            if (animation.Interval != interval) animation.Interval = interval;
            if (!animation.Enabled)
            {
                if (!busy) idleSince = fadeClock.Elapsed.TotalSeconds;
                animation.Start();
            }
        }

        private void PauseAnimation()
        {
            animation.Stop();
            foreach (TextFade fade in fades) fade.Finish();
        }

        // Maps a measured phase percentage onto the mark's overall fill. The
        // fill never moves backwards within one installation.
        private void SetOverall(int stage, int percent)
        {
            double from = StageStart[stage], to = StageStart[stage + 1];
            double value = from + (to - from) * Math.Max(0, Math.Min(100, percent)) / 100.0;
            if (value > hero.Progress) hero.Progress = value;
            if (!SetupTheme.Motion) hero.InvalidateMark();
        }

        // Short fade-in for status text that changes between phases. Colour set
        // by the form (for example the error colour) becomes the fade target.
        private sealed class TextFade
        {
            private readonly Label label;
            private readonly InstallerForm owner;
            private Color target;
            private string shownText;
            private double started = -1;
            private bool applying;
            internal TextFade(Label value, InstallerForm form)
            {
                label = value; owner = form; target = value.ForeColor; shownText = value.Text;
                label.ForeColorChanged += delegate
                {
                    if (applying) return;
                    target = label.ForeColor;
                    // Keep a running fade on its curve toward the new colour.
                    if (started >= 0) Step(owner.fadeClock.Elapsed.TotalSeconds);
                };
                label.TextChanged += delegate
                {
                    if (label.Text == shownText) return;
                    shownText = label.Text;
                    if (!SetupTheme.Motion || !label.IsHandleCreated || owner.WindowState == FormWindowState.Minimized) return;
                    started = owner.fadeClock.Elapsed.TotalSeconds;
                    Apply(0);
                    owner.ResumeAnimation();
                };
            }
            internal bool Step(double now)
            {
                if (started < 0) return false;
                double t = (now - started) / 0.32;
                if (t >= 1) { Finish(); return false; }
                Apply(SetupTheme.EaseOutCubic(t));
                return true;
            }
            internal void Finish()
            {
                if (started < 0) return;
                started = -1;
                Apply(1);
            }
            private void Apply(double amount)
            {
                Color back = label.Parent == null ? SetupTheme.Panel : label.Parent.BackColor;
                applying = true;
                try { label.ForeColor = amount >= 1 ? target : SetupTheme.Mix(SetupTheme.Mix(back, target, 0.18), target, amount); }
                finally { applying = false; }
            }
        }

        private static void ConfigureButton(Button button, string text, int width)
        {
            button.Text = text;
            button.MinimumSize = new Size(width, 42);
            button.Margin = new Padding(0, 0, 10, 0);
        }

        private static Label MakeLabel(string text, float size, bool bold)
        {
            Label label = new Label();
            label.Text = text;
            label.Font = new Font(SetupText.FontName, size, bold ? FontStyle.Bold : FontStyle.Regular);
            label.AutoSize = true;
            label.BackColor = Color.Transparent;
            return label;
        }

        private void SetDetails(bool visible)
        {
            detailsPanel.Visible = copyLog.Visible = visible;
            details.Text = visible ? SetupText.T("details.hide") : SetupText.T("details.show");
        }

        private void ApplyDarkTitleBar()
        {
            SetupTheme.ApplyTitleBar(this);
        }

        private string DefaultRoot()
        {
            string ownDirectory = Path.GetDirectoryName(Application.ExecutablePath);
            bool ownHasMarker = File.Exists(Path.Combine(ownDirectory, Program.InstalledMarker)) ||
                File.Exists(Path.Combine(ownDirectory, Program.InstallingMarker));
            bool explicitOwnSelection = InstallLocation.UseOwnSelection(startupAction, ownHasMarker);
            string preferred = InstallLocation.SelectDefault(ownDirectory, explicitOwnSelection,
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                !explicitOwnSelection && InstallLocation.PreferredDUsable());
            if (explicitOwnSelection) return preferred;
            string chosen = InstallLocation.AvoidOtherInstall(preferred, Program.Version, Program.MarkerVersion, Occupied);
            if (!String.Equals(chosen, preferred, StringComparison.OrdinalIgnoreCase))
            {
                string other = Program.MarkerVersion(preferred);
                otherInstallNotice = String.IsNullOrEmpty(other)
                    ? SetupText.F("notice.otherFiles", preferred, chosen)
                    : SetupText.F("notice.otherVersion", preferred, other, chosen);
            }
            return chosen;
        }

        private static bool Occupied(string root)
        {
            try { return Directory.Exists(root) && Directory.GetFileSystemEntries(root).Length > 0; }
            catch (IOException) { return true; }
            catch (UnauthorizedAccessException) { return true; }
            catch (ArgumentException) { return false; }
            catch (NotSupportedException) { return false; }
        }

        private void ChooseFolder()
        {
            using (FolderBrowserDialog picker = new FolderBrowserDialog())
            {
                picker.Description = SetupText.T("setup.pickerDescription");
                picker.ShowNewFolderButton = true;
                if (Directory.Exists(directory.Text)) picker.SelectedPath = directory.Text;
                if (picker.ShowDialog(this) == DialogResult.OK)
                {
                    string selected = picker.SelectedPath;
                    if (!Path.GetFileName(selected.TrimEnd('\\')).StartsWith("DeepSteam", StringComparison.OrdinalIgnoreCase) &&
                        !File.Exists(Path.Combine(selected, Program.InstallingMarker)) && !File.Exists(Path.Combine(selected, Program.InstalledMarker)))
                        selected = Path.Combine(selected, "DeepSteam");
                    directory.Text = selected;
                }
            }
        }

        private void UpdateButtons()
        {
            bool complete = IsComplete(directory.Text);
            directory.Enabled = browse.Enabled = !busy;
            shortcuts.Enabled = openAfter.Enabled = !busy;
            install.Enabled = !busy && !complete;
            start.Enabled = stop.Enabled = !busy && complete;
            cancel.Enabled = busy && installing && !cancelled;
            ((SetupButton)install).Primary = !complete;
            ((SetupButton)start).Primary = complete;
            bool resumable = false;
            try { resumable = !complete && File.Exists(Path.Combine(directory.Text, Program.InstallingMarker)) &&
                    !File.Exists(Path.Combine(directory.Text, Program.InstalledMarker)) && Program.MarkerVersion(directory.Text) == Program.Version; }
            catch (ArgumentException) { }
            catch (NotSupportedException) { }
            install.Text = resumable ? SetupText.T("setup.resume") : SetupText.T("setup.install");
            install.Invalidate();
            start.Invalidate();
        }

        private static bool IsComplete(string root)
        {
            // An installed launcher always owns its own folder, even after an in-place
            // runtime update moved the marker to a newer version than the launcher.
            // Any other folder counts as complete only for this installer's version.
            try
            {
                if (!File.Exists(Path.Combine(root, Program.InstalledMarker))) return false;
                string own = Path.GetDirectoryName(Application.ExecutablePath).TrimEnd('\\');
                return String.Equals(Path.GetFullPath(root).TrimEnd('\\'), own, StringComparison.OrdinalIgnoreCase) ||
                    Program.MarkerVersion(root) == Program.Version;
            }
            catch (ArgumentException) { return false; }
            catch (NotSupportedException) { return false; }
            catch (IOException) { return false; }
        }

        private string ValidatedRoot()
        {
            string root = Path.GetFullPath(directory.Text.Trim()).TrimEnd('\\');
            if (!Path.IsPathRooted(root) || root.StartsWith("\\\\") || root.Length <= 3)
                throw new IOException(SetupText.T("err.chooseLocalFolder"));
            if (root.Length > 100) throw new IOException(SetupText.T("err.pathTooLong"));
            Package.EnsureNoReparsePoint(root);
            return root;
        }

        private void BeginInstall()
        {
            if (busy) return;
            try
            {
                operationRoot = ValidatedRoot();
                string existing = Program.MarkerVersion(operationRoot);
                if (!String.IsNullOrEmpty(existing) && existing != Program.Version)
                    throw new IOException(SetupText.F("err.folderHasVersion", existing));
                if (Directory.Exists(operationRoot) && Directory.GetFileSystemEntries(operationRoot).Length > 0 &&
                    (!File.Exists(Path.Combine(operationRoot, Program.InstallingMarker)) || File.Exists(Path.Combine(operationRoot, Program.InstalledMarker))))
                    throw new IOException(SetupText.T("err.folderNotEmpty"));
                requestedLaunch = openAfter.Checked;
                BeginOperation(true, "install");
            }
            catch (Exception ex) { ShowError(ex.Message); }
        }

        private void BeginService(bool stopping)
        {
            if (busy) return;
            try
            {
                operationRoot = ValidatedRoot();
                if (!File.Exists(Path.Combine(operationRoot, Program.InstalledMarker)))
                    throw new IOException(SetupText.T("err.installUnfinished"));
                BeginOperation(false, stopping ? "stop" : "start");
            }
            catch (Exception ex) { ShowError(ex.Message); }
        }

        private void BeginOperation(bool isInstall, string action)
        {
            busy = true;
            installing = isInstall;
            cancelled = false;
            progress.Value = 0;
            progress.Failed = false;
            progress.Style = ProgressBarStyle.Continuous;
            progressValue.Text = isInstall ? "0%" : SetupText.T("phase.preparing");
            phaseLabel.ForeColor = SetupTheme.Ink;
            phaseLabel.Text = isInstall ? SetupText.T("phase.verifyingPackage") : action == "stop" ? SetupText.T("phase.stopping") : SetupText.T("phase.starting");
            state.Text = isInstall ? SetupText.T("state.verifyingPackage") : action == "stop" ? SetupText.T("state.stopping") : SetupText.T("state.starting");
            tipIndex = -1;
            if (isInstall) { hero.Progress = 0; hero.InvalidateMark(); }
            progress.Busy = true;
            motionClock.Restart();
            ResumeAnimation();
            UpdateButtons();
            worker.RunWorkerAsync(new Operation { Action = action, Root = operationRoot, Shortcuts = shortcuts.Checked });
        }

        private void DoWork(object sender, DoWorkEventArgs e)
        {
            Operation op = (Operation)e.Argument;
            if (op.Action == "install")
            {
                Log("Installation directory: " + op.Root);
                PayloadSummary summary = Package.Validate(delegate(int value) {
                    if (cancelled) throw new OperationCanceledException();
                    UI(delegate { progress.Value = value; progressValue.Text = value + "%"; phaseLabel.Text = SetupText.T("phase.verifyingPackage"); SetOverall(0, value); });
                });
                Package.EnsureDiskSpace(op.Root, summary.Bytes);
                Directory.CreateDirectory(op.Root);
                File.WriteAllText(Path.Combine(op.Root, Program.InstallingMarker), "DeepSteam " + Program.Version, new UTF8Encoding(false));
                SetStatus(SetupText.T("state.extracting"), false);
                Package.Unpack(op.Root, Log, SetProgress, delegate { return cancelled; });
                if (cancelled) throw new OperationCanceledException();
                CopyLauncher(op.Root);
                SetStatus(SetupText.T("state.verifyingFiles"), true);
                RunScript(op.Root, "Install-DeepSteam.ps1", true);
                if (cancelled) throw new OperationCanceledException();
                UI(delegate { phaseLabel.Text = SetupText.T("phase.registering"); progressValue.Text = SetupText.T("progress.lastStep"); progress.Style = ProgressBarStyle.Continuous; SetOverall(4, 0); });
                File.WriteAllText(Path.Combine(op.Root, Program.InstalledMarker), "DeepSteam " + Program.Version + "\r\n" + DateTime.UtcNow.ToString("o"), new UTF8Encoding(false));
                if (File.Exists(Path.Combine(op.Root, Program.InstallingMarker))) Package.WhenFree(delegate { File.Delete(Path.Combine(op.Root, Program.InstallingMarker)); });
                UninstallRegistration.Register(op.Root);
                if (op.Shortcuts)
                {
                    try { CreateShortcuts(op.Root); }
                    catch (Exception ex) { Log("Installation completed, but desktop shortcuts could not be created: " + ex.Message + "; open DeepSteam.exe in the installation directory instead."); }
                }
                Log("Installation complete. Launch DeepSteam, then connect a model or open a workspace from the sidebar.");
            }
            else RunScript(op.Root, op.Action == "stop" ? "Stop-DeepSteam.ps1" : "Start-DeepSteam.ps1", false);
            e.Result = op.Action;
        }

        private static void CopyLauncher(string root)
        {
            string destination = Path.Combine(root, "DeepSteam.exe");
            if (String.Equals(Path.GetFullPath(destination), Path.GetFullPath(Application.ExecutablePath), StringComparison.OrdinalIgnoreCase)) return;
            if (!File.Exists(destination)) Package.WriteBootstrap(Application.ExecutablePath, destination);
        }

        private void RunScript(string root, string scriptName, bool cancellable)
        {
            string script = Path.Combine(root, "installer", scriptName);
            if (!File.Exists(script)) throw new FileNotFoundException(SetupText.T("err.launchFileMissing"), scriptName);
            ProcessStartInfo info = new ProcessStartInfo();
            info.FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "WindowsPowerShell", "v1.0", "powershell.exe");
            info.Arguments = "-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File " + Quote(script) + " -InstallRoot " + Quote(root);
            info.WorkingDirectory = root;
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            info.RedirectStandardOutput = true;
            info.RedirectStandardError = true;
            info.StandardOutputEncoding = Encoding.UTF8;
            info.StandardErrorEncoding = Encoding.UTF8;
            using (Process process = new Process())
            {
                process.StartInfo = info;
                process.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e) {
                    if (e.Data != null) { Log(e.Data); if (cancellable) ReceiveInstallProgress(e.Data); }
                };
                process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e) { if (e.Data != null) Log(e.Data); };
                KillJob job = cancellable ? new KillJob() : null;
                try
                {
                    lock (processLock)
                    {
                        if (cancelled) throw new OperationCanceledException();
                        process.Start();
                        try { if (job != null) job.Add(process); }
                        catch { try { process.Kill(); } catch { } throw; }
                        activeJob = job;
                    }
                    process.BeginOutputReadLine();
                    process.BeginErrorReadLine();
                    process.WaitForExit();
                    if (cancelled) throw new OperationCanceledException();
                    if (process.ExitCode != 0) throw new IOException(SetupText.F("err.operationExitCode", process.ExitCode));
                }
                finally
                {
                    lock (processLock) { activeJob = null; if (job != null) job.Dispose(); }
                }
            }
        }

        private void CancelInstall()
        {
            if (!busy || !installing) return;
            cancelled = true;
            lock (processLock) { if (activeJob != null) activeJob.Dispose(); }
            state.Text = SetupText.T("state.cancelling");
            phaseLabel.Text = SetupText.T("phase.cancelling");
            UpdateButtons();
        }

        private void Completed(object sender, RunWorkerCompletedEventArgs e)
        {
            bool wasInstall = installing;
            busy = installing = false;
            progress.Busy = false;
            idleSince = fadeClock.Elapsed.TotalSeconds;
            // The mark finishes its current motion and settles; the frame timer
            // then stops itself (see the Tick handler).
            ResumeAnimation();
            progress.Style = ProgressBarStyle.Continuous;
            if (cancelled || e.Error is OperationCanceledException)
            {
                state.Text = SetupText.T("state.cancelled");
                phaseLabel.Text = SetupText.T("phase.paused");
                progressValue.Text = SetupText.T("progress.cancelled");
                tip.Text = SetupText.T("tip.cancelled");
                Log(state.Text);
            }
            else if (e.Error != null) ShowError(e.Error.Message);
            else
            {
                progress.Value = 100;
                string action = e.Result as string;
                if (action == "install") { hero.Progress = 1; hero.InvalidateMark(); }
                state.Text = action == "install" ? SetupText.T("state.installDone") : action == "stop" ? SetupText.T("state.stopped") : SetupText.T("state.opened");
                phaseLabel.Text = action == "install" ? SetupText.T("phase.installDone") : action == "stop" ? SetupText.T("phase.stopped") : SetupText.T("phase.opened");
                progressValue.Text = "100%";
                tip.Text = action == "stop" ? SetupText.T("tip.recordsKept") : SetupText.T("brand.tagline");
                Log(state.Text);
            }
            UpdateButtons();
            // The installed launch/stop entry is a bootstrap, not a second
            // persistent application. Successful handoff must release its PE
            // file so a later uninstall can remove the installed launcher.
            if (!wasInstall && e.Error == null && !cancelled &&
                (startupAction == "--launch" || startupAction == "--stop")) { Close(); return; }
            if (closeAfterCancel) { Close(); return; }
            if (wasInstall && e.Error == null && !cancelled && requestedLaunch) BeginService(false);
        }

        private void ClosingForm(object sender, FormClosingEventArgs e)
        {
            if (!busy) return;
            e.Cancel = true;
            if (installing && SetupDialog.ShowQuestion(this, SetupText.T("dialog.cancelInstallQuestion"), "DeepSteam") == DialogResult.Yes)
            {
                closeAfterCancel = true;
                CancelInstall();
            }
            else if (!installing) state.Text = SetupText.T("state.waitForOperation");
        }

        private void SetProgress(int value)
        {
            UI(delegate { progress.Style = ProgressBarStyle.Continuous; progress.Value = Math.Max(0, Math.Min(100, value)); progressValue.Text = progress.Value + "%"; phaseLabel.Text = SetupText.T("phase.extracting"); SetOverall(1, progress.Value); });
        }

        private void SetStatus(string message, bool indeterminate)
        {
            UI(delegate { state.Text = message; phaseLabel.Text = indeterminate ? SetupText.T("phase.verifyingFiles") : SetupText.T("phase.extracting"); progress.Value = 0; progressValue.Text = "0%"; progress.Style = ProgressBarStyle.Continuous; SetOverall(indeterminate ? 2 : 1, 0); });
        }

        private void ReceiveInstallProgress(string line)
        {
            string phase; int percent;
            if (!InstallProgress.TryParse(line, out phase, out percent)) return;
            bool runtime = line.StartsWith("Runtime:", StringComparison.Ordinal);
            UI(delegate { phaseLabel.Text = phase; progress.Style = ProgressBarStyle.Continuous; progress.Value = percent; progressValue.Text = percent + "%"; SetOverall(runtime ? 3 : 2, percent); });
        }

        private void ShowError(string message)
        {
            state.Text = SetupText.F("state.notFinished", message);
            phaseLabel.Text = SetupText.T("phase.needsAttention");
            phaseLabel.ForeColor = SetupTheme.Destructive;
            progress.Failed = true;
            progressValue.Text = SetupText.T("progress.notFinished");
            tip.Text = SetupText.T("tip.seeDetails");
            SetDetails(true);
            Log(state.Text);
        }

        private void Log(string message)
        {
            string safe = Regex.Replace(message, @"(?i)(api[_-]?key|access[_-]?token|refresh[_-]?token|authorization)(\s*[:=]\s*)\S+", "$1$2[hidden]");
            safe = Regex.Replace(safe, @"(https?://)[^\s/@]+:[^\s/@]+@", "$1[hidden]@");
            safe = Regex.Replace(safe, @"\bsk-[A-Za-z0-9_-]{16,}\b", "[hidden]");
            if (safe.Length > 4000) safe = safe.Substring(0, 4000) + " …";
            UI(delegate
            {
                if (output.TextLength > 180000) output.Text = output.Text.Substring(output.TextLength - 120000);
                output.AppendText(safe + Environment.NewLine);
            });
        }

        private void UI(Action action)
        {
            if (IsDisposed || !IsHandleCreated) return;
            try { if (InvokeRequired) BeginInvoke(action); else action(); }
            catch (InvalidOperationException) { }
        }

        internal static string Quote(string text)
        {
            StringBuilder result = new StringBuilder("\"");
            int slashes = 0;
            foreach (char c in text)
            {
                if (c == '\\') { slashes++; continue; }
                if (c == '"') { result.Append('\\', slashes * 2 + 1); result.Append(c); slashes = 0; continue; }
                result.Append('\\', slashes); slashes = 0; result.Append(c);
            }
            result.Append('\\', slashes * 2);
            return result.Append('"').ToString();
        }

        internal static void CreateShortcuts(string root)
        {
            string desktop = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
            MakeShortcut(Path.Combine(desktop, "DeepSteam.lnk"), root, "--launch", SetupText.T("shortcut.launchDescription"));
            MakeShortcut(Path.Combine(desktop, ShortcutFileName(SetupText.T("shortcut.stopName"))), root, "--stop", SetupText.T("shortcut.stopDescription"));
            UninstallRegistration.CreateUninstallShortcut(root);
        }

        // A translated name never adds a path separator or a reserved character.
        internal static string ShortcutFileName(string name)
        {
            StringBuilder clean = new StringBuilder();
            foreach (char c in name) clean.Append(Array.IndexOf(Path.GetInvalidFileNameChars(), c) >= 0 ? '_' : c);
            string text = clean.ToString().Trim().TrimEnd('.');
            return (text.Length == 0 ? "Stop DeepSteam" : text) + ".lnk";
        }

        private static void MakeShortcut(string file, string root, string args, string description)
        {
            // Preserve unrelated existing shortcuts instead of silently replacing them.
            if (File.Exists(file)) file = Path.Combine(Path.GetDirectoryName(file), Path.GetFileNameWithoutExtension(file) + " " + Program.Version + ".lnk");
            if (File.Exists(file)) return;
            ShellLink.Save(file, Path.Combine(root, "DeepSteam.exe"), args, root, description, Path.Combine(root, "DeepSteam.ico"));
        }

        private sealed class Operation
        {
            internal string Action;
            internal string Root;
            internal bool Shortcuts;
        }
    }

    // Per-user uninstall registration. The manifest is anchored in HKCU so a
    // forged marker, edited file list or a neighbouring installation cannot
    // authorize deletion. Only packaged program files are candidates; neither
    // an entire install folder nor a workspace is recursively removed.
    internal sealed class UninstallContext
    {
        internal string Root, Id, Version, Manifest;
        internal List<UninstallFile> Files = new List<UninstallFile>();
        internal List<UninstallLink> Links = new List<UninstallLink>();
        internal List<string> DataRoots = new List<string>();
        // A verified pre-removal snapshot only adds protection. It lets a
        // partially removed install retry after its Python reader is gone.
        internal bool WorkspaceSnapshotReady;
        internal List<string> WorkspaceSnapshot = new List<string>();
    }
    internal sealed class UninstallFile { internal string Path, Hash; internal long Bytes; }
    internal sealed class UninstallLink { internal string Path, Target; }

    internal static class UninstallRegistration
    {
        internal const string ManifestName = ".deepsteam-uninstall-manifest";
        internal const string IdName = ".deepsteam-uninstall-id";
        internal const string RegistryParent = @"Software\Microsoft\Windows\CurrentVersion\Uninstall";
        internal static string RegistryName(string id) { return RegistryParent + "\\DeepSteam-" + id; }
        internal static string B64(string value) { return Convert.ToBase64String(Encoding.UTF8.GetBytes(value)); }
        internal static string UnB64(string value) { return Encoding.UTF8.GetString(Convert.FromBase64String(value)); }
        [ThreadStatic] private static byte[] hashBuffer;
        internal static string Sha(string path)
        { return Sha(path, null); }
        internal static string Sha(string path, Action<int> bytesRead)
        {
            PlainPath(path);
            using (FileStream input = new FileStream(Package.Extended(path), FileMode.Open, FileAccess.Read, FileShare.Read, 64 * 1024, FileOptions.SequentialScan))
            using (SHA256 sha = Package.CreateSha256())
            {
                byte[] buffer = hashBuffer ?? (hashBuffer = new byte[64 * 1024]); int count;
                while ((count = input.Read(buffer, 0, buffer.Length)) != 0)
                { sha.TransformBlock(buffer, 0, count, buffer, 0); if (bytesRead != null) bytesRead(count); }
                sha.TransformFinalBlock(buffer, 0, 0);
                return BitConverter.ToString(sha.Hash).Replace("-", "").ToLowerInvariant();
            }
        }
        internal static object Json(string path)
        {
            Assembly assembly = Assembly.Load("System.Web.Extensions, Version=4.0.0.0, Culture=neutral, PublicKeyToken=31bf3856ad364e35");
            Type type = assembly.GetType("System.Web.Script.Serialization.JavaScriptSerializer", true);
            object serializer = Activator.CreateInstance(type);
            type.GetProperty("MaxJsonLength").SetValue(serializer, 64 * 1024 * 1024, null);
            return type.GetMethod("DeserializeObject").Invoke(serializer, new object[] { File.ReadAllText(Package.Extended(path), Encoding.UTF8) });
        }
        internal static string Root(string value)
        {
            if (String.IsNullOrEmpty(value) || !Path.IsPathRooted(value) || value.StartsWith("\\\\") || value.StartsWith("//") || value.StartsWith(@"\\?\"))
                throw new IOException("The uninstall location must be an absolute path on a regular local drive.");
            string full = Path.GetFullPath(value).TrimEnd('\\');
            if (full.Length <= 3 || String.Equals(full, Path.GetPathRoot(full).TrimEnd('\\'), StringComparison.OrdinalIgnoreCase))
                throw new IOException("A drive root cannot be used as the uninstall location.");
            foreach (string segment in value.Replace('/', '\\').Split('\\'))
                if (segment == "." || segment == ".." || segment.EndsWith(".") || segment.EndsWith(" "))
                    throw new IOException("The uninstall location contains an ambiguous path.");
            PlainPath(full);
            return full;
        }
        internal static void PlainPath(string path)
        {
            string current = Path.GetFullPath(path);
            while (!String.IsNullOrEmpty(current))
            {
                try
                {
                    if ((File.GetAttributes(Package.Extended(current)) & FileAttributes.ReparsePoint) != 0)
                        throw new IOException("The uninstall path cannot pass through links or directory junctions. Files were preserved.");
                }
                catch (FileNotFoundException) { }
                catch (DirectoryNotFoundException) { }
                current = Path.GetDirectoryName(current);
            }
        }
        internal static string Child(string root, string value)
        {
            string normal = Package.EntryPath(value).TrimEnd('/');
            string full = Path.GetFullPath(Path.Combine(root, normal.Replace('/', '\\')));
            if (!full.StartsWith(root + "\\", StringComparison.OrdinalIgnoreCase)) throw new IOException("An uninstall file escapes the installation directory.");
            return full;
        }
        internal static bool Under(string path, string folder)
        {
            return String.Equals(path, folder, StringComparison.OrdinalIgnoreCase) || path.StartsWith(folder.TrimEnd('\\') + "\\", StringComparison.OrdinalIgnoreCase);
        }
        internal static bool Protected(string path)
        {
            string value = path.Replace('\\', '/').ToLowerInvariant();
            // These exact factory files describe packaged document engines. They are
            // not account or workspace configuration. Ownership still requires
            // the reviewed SHA; edited installed bytes remain user-owned.
            bool factoryDocumentConfig = value == "runtime/python/lib/site-packages/rapidocr/config.yaml" ||
                value == "runtime/python/lib/site-packages/pageindex/config.yaml";
            bool factoryMineruMetadata = value == "runtime/mineru/runtime.json";
            bool factoryReport = value == "reports/demo-lesson-video.mp4" || value == "reports/usability-repair-manifest.json";
            foreach (string prefix in new string[] { "data", "logs", "cache", "reports", "extensions", "runtime/temp", "runtime/deeptutor-home", "runtime/harness-state", "runtime/openmaic-standalone/data", "upstream/openmaic/data" })
                if ((value == prefix || value.StartsWith(prefix + "/", StringComparison.Ordinal)) && !factoryReport) return true;
            return value == "deepsteam-storage.json" || value.EndsWith("/process.json") || (value.EndsWith("/runtime.json") && !factoryMineruMetadata) ||
                value.EndsWith("/workspace-folders.json") || value.EndsWith("/desktop-claims.json") || value.EndsWith(".sqlite3") ||
                value.EndsWith(".sqlite3-wal") || value.EndsWith(".sqlite3-shm") || value.EndsWith(".log") ||
                value.Contains("/.local/") || value.Contains("/desktop-claims/") || (value.EndsWith("/config.yaml") && !factoryDocumentConfig) ||
                value.EndsWith("/config.json") || value.EndsWith("/settings.json") || value == "installer/deepsteam-uninstall-retained.txt";
        }
        internal static void Register(string root)
        {
            root = Root(root);
            string completed = Path.Combine(root, Program.InstalledMarker); PlainPath(completed);
            if (!File.Exists(completed) || new FileInfo(completed).Length > 8192) throw new IOException("Installation is incomplete; an uninstall entry cannot be registered.");
            string firstLine = File.ReadAllLines(completed, Encoding.UTF8)[0];
            if (!firstLine.StartsWith("DeepSteam ", StringComparison.Ordinal) || firstLine.Length <= 10) throw new IOException("The installation completion marker is invalid.");
            string executable = Path.Combine(root, "Uninstall-DeepSteam.exe");
            UninstallContext previous = null;
            if (File.Exists(Path.Combine(root, IdName)))
            {
                // Re-registration has to validate the earlier trusted record
                // before it can replace only the public uninstaller binary.
                previous = Verify(root);
            }
            PlainPath(executable);
            if (File.Exists(executable)) File.Delete(executable);
            Package.WriteBootstrap(Application.ExecutablePath, executable);
            string id = Guid.NewGuid().ToString("N");
            string previousId = File.Exists(Path.Combine(root, IdName)) ? File.ReadAllText(Path.Combine(root, IdName)).Trim() : null;
            UninstallContext context = new UninstallContext { Root = root, Id = previousId ?? id, Version = firstLine.Substring(10),
                Manifest = Path.Combine(root, ManifestName) };
            Dictionary<string, object> payload = (Dictionary<string, object>)Json(Path.Combine(root, "installer", "payload-manifest.json"));
            HashSet<string> names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (object raw in (object[])payload["files"])
            {
                Dictionary<string, object> row = (Dictionary<string, object>)raw;
                string name = Package.EntryPath((string)row["path"]).TrimEnd('/');
                if (Protected(name)) continue;
                Child(root, name);
                if (!names.Add(name)) throw new IOException("The uninstall manifest contains a duplicate path.");
                context.Files.Add(new UninstallFile { Path = name, Hash = (string)row["sha256"], Bytes = Convert.ToInt64(row["bytes"]) });
            }
            foreach (string name in new string[] { "DeepSteam.exe", "Uninstall-DeepSteam.exe", "installer/payload-manifest.json", Program.InstalledMarker })
            {
                string target = Child(root, name);
                context.Files.RemoveAll(delegate(UninstallFile item) { return String.Equals(item.Path, name, StringComparison.OrdinalIgnoreCase); });
                context.Files.Add(new UninstallFile { Path = name, Hash = Sha(target), Bytes = new FileInfo(target).Length });
            }
            string linksPath = Path.Combine(root, "installer", "junctions.json");
            if (File.Exists(linksPath) && !context.Files.Exists(delegate(UninstallFile item) { return String.Equals(item.Path, "installer/junctions.json", StringComparison.OrdinalIgnoreCase); }))
                context.Files.Add(new UninstallFile { Path = "installer/junctions.json", Hash = Sha(linksPath), Bytes = new FileInfo(linksPath).Length });
            if (File.Exists(linksPath))
            {
                object linksValue = Json(linksPath);
                object[] links = linksValue is object[] ? (object[])linksValue : (object[])((Dictionary<string, object>)linksValue)["junctions"];
                foreach (object raw in links)
                {
                    Dictionary<string, object> row = (Dictionary<string, object>)raw;
                    string path = (string)row["path"], target = (string)row["target"];
                    Child(root, path); Child(root, target);
                    context.Links.Add(new UninstallLink { Path = path, Target = target });
                }
            }
            context.DataRoots.Add(root);
            if (previous != null)
                foreach (string folder in previous.DataRoots)
                    if (!String.Equals(folder, root, StringComparison.OrdinalIgnoreCase)) context.DataRoots.Add(folder);
            Write(context);
            CreateUninstallShortcut(root);
        }
        internal static void AtomicBytes(string path, byte[] bytes)
        {
            string temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            using (FileStream stream = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            { stream.Write(bytes, 0, bytes.Length); stream.Flush(true); }
            // As long as Package.WhenFree waits. Replacing a file that is open has other reasons as well.
            for (int waited = 0; ; waited += 50)
            {
                try
                {
                    if (File.Exists(path)) File.Replace(temporary, path, null);
                    else File.Move(temporary, path);
                    return;
                }
                catch (IOException) { if (waited >= 10000) throw; }
                catch (UnauthorizedAccessException) { if (waited >= 10000) throw; }
                Thread.Sleep(50);
            }
        }
        internal static string ManifestText(UninstallContext context)
        {
            Root(context.Root);
            StringBuilder data = new StringBuilder("DeepSteamUninstallV1\n");
            data.Append(context.Id).Append('\n').Append(B64(context.Root)).Append('\n').Append(B64(context.Version)).Append('\n');
            foreach (UninstallFile row in context.Files)
                data.Append("F\t").Append(B64(row.Path)).Append('\t').Append(row.Hash).Append('\t').Append(row.Bytes).Append('\n');
            foreach (UninstallLink row in context.Links)
                data.Append("J\t").Append(B64(row.Path)).Append('\t').Append(B64(row.Target)).Append('\n');
            foreach (string folder in context.DataRoots) data.Append("D\t").Append(B64(folder)).Append('\n');
            if (context.WorkspaceSnapshotReady)
            {
                data.Append("S\tworkspaces-v1\n");
                foreach (string folder in context.WorkspaceSnapshot) data.Append("W\t").Append(B64(folder)).Append('\n');
            }
            return data.ToString();
        }
        internal static void Write(UninstallContext context)
        {
            AtomicBytes(context.Manifest, new UTF8Encoding(false).GetBytes(ManifestText(context)));
#if DEEPSTEAM_REVIEW_TEST
            ReviewFaults.AfterWrite("manifest");
#endif
            AtomicBytes(Path.Combine(context.Root, IdName), new UTF8Encoding(false).GetBytes(context.Id));
#if DEEPSTEAM_REVIEW_TEST
            ReviewFaults.AfterWrite("identity");
#endif
            using (RegistryKey key = Registry.CurrentUser.CreateSubKey(RegistryName(context.Id)))
            {
                key.SetValue("DisplayName", SetupText.T("app.displayName")); key.SetValue("Publisher", "DeepSteam");
                key.SetValue("DisplayVersion", context.Version); key.SetValue("InstallLocation", context.Root);
                key.SetValue("DisplayIcon", Path.Combine(context.Root, "DeepSteam.exe"));
                key.SetValue("UninstallString", InstallerForm.Quote(Path.Combine(context.Root, "Uninstall-DeepSteam.exe")));
                key.SetValue("InstallationId", context.Id); key.SetValue("ManifestSha256", Sha(context.Manifest));
                key.SetValue("NoModify", 1, RegistryValueKind.DWord); key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
            }
#if DEEPSTEAM_REVIEW_TEST
            ReviewFaults.AfterWrite("registry");
#endif
        }
        internal static void BindData(string root, string dataRoot)
        {
            UninstallContext context = Verify(root);
            dataRoot = Root(dataRoot);
            if (String.Equals(dataRoot, context.Root, StringComparison.OrdinalIgnoreCase)) return;
            if (Under(dataRoot, context.Root) || Under(context.Root, dataRoot)) throw new IOException("Data and program directories cannot overlap.");
            // A small existing local routing file is authoritative only for
            // binding; it never grants permission to delete by itself.
            string routing = Path.Combine(context.Root, "deepsteam-storage.json"); PlainPath(routing);
            if (!File.Exists(routing) || new FileInfo(routing).Length > 8192) throw new IOException("An external data location was not configured for this installation.");
            Dictionary<string, object> value = (Dictionary<string, object>)Json(routing);
            if (value.Count != 2 || Convert.ToInt32(value["version"]) != 1 || !String.Equals(Root((string)value["state_root"]), dataRoot, StringComparison.OrdinalIgnoreCase))
                throw new IOException("External data settings do not match.");
            if (!Directory.Exists(dataRoot) || !Path.GetFileName(dataRoot).StartsWith("DeepSteam-Data", StringComparison.OrdinalIgnoreCase))
                throw new IOException("Only a dedicated directory explicitly named DeepSteam-Data can be bound. Other directories are preserved.");
            string marker = Path.Combine(dataRoot, ".deepsteam-data-owner"); PlainPath(marker);
            if (File.Exists(marker) && File.ReadAllText(marker).Trim() != context.Id)
            {
                string earlier = File.ReadAllText(marker).Trim();
                if (!Regex.IsMatch(earlier, "^[a-f0-9]{32}$")) throw new IOException("The data ownership marker is invalid. Registration was not changed.");
                using (RegistryKey previousOwner = Registry.CurrentUser.OpenSubKey(RegistryName(earlier)))
                    if (previousOwner != null) throw new IOException("The data still belongs to another installation. Registration was not changed.");
            }
            File.WriteAllText(marker, context.Id, new UTF8Encoding(false));
            if (!context.DataRoots.Exists(delegate(string folder) { return String.Equals(folder, dataRoot, StringComparison.OrdinalIgnoreCase); })) context.DataRoots.Add(dataRoot);
            Write(context);
        }
        internal static UninstallContext Verify(string root)
        {
            root = Root(root);
            string marker = Path.Combine(root, IdName);
            if (!File.Exists(marker) || new FileInfo(marker).Length > 64) throw new IOException("No trusted registration was found for this installation. No files were deleted.");
            PlainPath(marker);
            string id = File.ReadAllText(marker).Trim();
            if (!Regex.IsMatch(id, "^[a-f0-9]{32}$")) throw new IOException("The installation identity is invalid. No files were deleted.");
            string expected;
            using (RegistryKey key = Registry.CurrentUser.OpenSubKey(RegistryName(id)))
            {
                if (key == null) throw new IOException("No Windows uninstall registration was found for the current account. No files were deleted.");
                if (!String.Equals(key.GetValue("InstallationId") as string, id, StringComparison.Ordinal))
                    throw new IOException("The Windows uninstall identity does not match this installation. No files were deleted.");
                if (!String.Equals(key.GetValue("InstallLocation") as string, root, StringComparison.OrdinalIgnoreCase))
                    throw new IOException("The installation directory does not match the Windows registration. No files were deleted.");
                expected = key.GetValue("ManifestSha256") as string;
            }
            return Read(root, id, expected);
        }
        internal static UninstallContext Read(string root, string id, string expected)
        {
            root = Root(root);
            string file = Path.Combine(root, ManifestName);
            PlainPath(file);
            if (!File.Exists(file) || new FileInfo(file).Length > 64 * 1024 * 1024 || !Regex.IsMatch(expected ?? "", "^[a-f0-9]{64}$") || Sha(file) != expected)
                throw new IOException("The uninstall manifest was modified or is incomplete. No files were deleted.");
            string[] lines = File.ReadAllLines(file, Encoding.UTF8);
            if (lines.Length < 5 || lines[0] != "DeepSteamUninstallV1" || lines[1] != id ||
                !String.Equals(UnB64(lines[2]), root, StringComparison.OrdinalIgnoreCase)) throw new IOException("Uninstall identity verification failed.");
            UninstallContext context = new UninstallContext { Root = root, Id = id, Version = UnB64(lines[3]), Manifest = file };
            HashSet<string> names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            for (int index = 4; index < lines.Length; index++)
            {
                if (lines[index].Length == 0) continue;
                string[] row = lines[index].Split('\t');
                if (row[0] == "F" && row.Length == 4)
                {
                    string path = UnB64(row[1]); Child(root, path);
                    if (!names.Add(path) || Protected(path) || !Regex.IsMatch(row[2], "^[a-f0-9]{64}$")) throw new IOException("The uninstall file manifest is unsafe.");
                    long length; if (!Int64.TryParse(row[3], out length) || length < 0) throw new IOException("An uninstall file length is invalid.");
                    context.Files.Add(new UninstallFile { Path = path, Hash = row[2], Bytes = length });
                }
                else if (row[0] == "J" && row.Length == 3)
                {
                    string path = UnB64(row[1]), target = UnB64(row[2]); Child(root, path); Child(root, target);
                    if (!names.Add(path)) throw new IOException("The uninstall link manifest contains a duplicate entry.");
                    context.Links.Add(new UninstallLink { Path = path, Target = target });
                }
                else if (row[0] == "D" && row.Length == 2)
                {
                    string target = Root(UnB64(row[1]));
                    if (!String.Equals(target, root, StringComparison.OrdinalIgnoreCase) && (Under(target, root) || Under(root, target)))
                        throw new IOException("The external data directory cannot overlap the program directory.");
                    context.DataRoots.Add(target);
                }
                else if (row[0] == "S" && row.Length == 2 && row[1] == "workspaces-v1" && !context.WorkspaceSnapshotReady)
                    context.WorkspaceSnapshotReady = true;
                else if (row[0] == "W" && row.Length == 2 && context.WorkspaceSnapshotReady)
                {
                    string folder = UnB64(row[1]);
                    if (!Path.IsPathRooted(folder)) throw new IOException("The workspace protection snapshot contains an invalid path.");
                    context.WorkspaceSnapshot.Add(Path.GetFullPath(folder).TrimEnd('\\'));
                }
                else throw new IOException("The uninstall manifest format is invalid.");
            }
            if (!context.Files.Exists(delegate(UninstallFile row) { return row.Path == Program.InstalledMarker; }) ||
                !context.Files.Exists(delegate(UninstallFile row) { return row.Path == "Uninstall-DeepSteam.exe"; }) || context.DataRoots.Count == 0)
                throw new IOException("The uninstall manifest lacks the installation identity or program entry.");
            string installed = Path.Combine(root, Program.InstalledMarker);
            UninstallFile installedRow = context.Files.Find(delegate(UninstallFile row) { return row.Path == Program.InstalledMarker; });
            PlainPath(installed);
            if (!File.Exists(installed) || Sha(installed) != installedRow.Hash || !File.ReadAllText(installed).StartsWith("DeepSteam " + context.Version + "\r\n", StringComparison.Ordinal))
                throw new IOException("Installation completion verification failed. No files were deleted.");
            return context;
        }
        internal static void CreateUninstallShortcut(string root)
        {
            CreateUninstallShortcut(root, Environment.GetFolderPath(Environment.SpecialFolder.Programs));
        }
        // Written like the other shortcuts: the installation folder or the account may be
        // named in a script that the code page of the computer lacks.
        internal static void CreateUninstallShortcut(string root, string programs)
        {
            string idFile = Path.Combine(root, IdName);
            if (!File.Exists(idFile)) return;
            string id = File.ReadAllText(idFile).Trim();
            if (!Regex.IsMatch(id, "^[a-f0-9]{32}$")) throw new IOException("Cannot create an uninstall entry for an unknown installation.");
            string folder = Path.Combine(programs, "DeepSteam-" + id.Substring(0, 8));
            PlainPath(folder); Directory.CreateDirectory(folder);
            string destination = Path.Combine(folder, "Uninstall DeepSteam.lnk"), program = Path.Combine(root, "Uninstall-DeepSteam.exe");
            PlainPath(destination);
            if (File.Exists(destination))
            {
                string existing, arguments;
                ShellLink.Read(destination, out existing, out arguments);
                if (!String.Equals(existing, program, StringComparison.OrdinalIgnoreCase))
                    throw new IOException("The Start menu uninstall entry points to another program. The entry was preserved.");
            }
            ShellLink.Save(destination, program, "", root, "Uninstall DeepSteam; preserve learning records and user workspaces by default", Path.Combine(root, "Uninstall-DeepSteam.ico"));
        }
    }

    // Incremental updates preserve the earlier HKCU-anchored ownership list.
    // The updater never scans the installation to adopt arbitrary user files.
    internal static class UninstallUpgrade
    {
        // Exact immutable SDK source locations contain words also used by private
        // state folders. This exception permits code files only, never tokens,
        // accounts or configuration, and the receipt SHA remains mandatory.
        private static bool FactorySdkCode(string value)
        {
            string sdk = "runtime/harness/node_modules/@anthropic-ai/sdk/";
            string[] credentialNames = { "credential-chain", "identity-token", "oidc-federation", "token-cache", "types", "user-oauth" };
            string[] workspaceNames = { "index", "members", "rate-limits", "service-accounts", "workspaces" };
            string[] prefixes = { "lib/credentials/", "resources/beta/organization/workspaces/", "src/lib/credentials/", "src/resources/beta/organization/workspaces/" };
            string[] compiledSuffixes = { ".js", ".js.map", ".mjs", ".mjs.map", ".d.ts", ".d.ts.map", ".d.mts", ".d.mts.map" };
            for (int index = 0; index < prefixes.Length; index++)
            {
                string prefix = sdk + prefixes[index];
                if (!value.StartsWith(prefix, StringComparison.Ordinal)) continue;
                string leaf = value.Substring(prefix.Length);
                string[] names = (index == 0 || index == 2) ? credentialNames : workspaceNames;
                string[] suffixes = index >= 2 ? new string[] { ".ts" } : compiledSuffixes;
                foreach (string name in names)
                    foreach (string suffix in suffixes)
                        if (leaf == name + suffix) return true;
                return false;
            }
            return false;
        }
        private static bool FactoryMineruModel(string value)
        {
            string prefix = "models/mineru/";
            if (!value.StartsWith(prefix, StringComparison.Ordinal)) return false;
            string leaf = value.Substring(prefix.Length);
            foreach (string model in new string[] {
                "mineru-4_models_onnx/layout/pp-doclayoutv2/inference.onnx", "mineru-4_models_onnx/layout/pp-doclayoutv2/inference.yml",
                "mineru-4_models_onnx/mfr/pp_formulanet_plus_m/pp-formulanet_plus-m.onnx", "mineru-4_models_onnx/mfr/pp_formulanet_plus_m/pp-formulanet_plus-m_inference.yml",
                "mineru-4_models_onnx/ocr/paddleocr/ch_pp-ocrv6_small_rec_infer.onnx", "mineru-4_models_onnx/ocr/paddleocr/ch_pp-ocrv6_small_rec_inference.yml",
                "mineru-4_models_onnx/ocr/paddleocr/ch_pp-ocrv6_tiny_det_infer.onnx", "mineru-4_models_onnx/ocr/paddleocr/ch_pp-ocrv6_tiny_det_inference.yml",
                "mineru-4_models_onnx/ocr/paddleocr/seal_pp-ocrv4_det_infer.onnx", "mineru-4_models_onnx/ocr/paddleocr/seal_pp-ocrv4_det_inference.yml",
                "mineru-4_models_onnx/readme.md", "mineru-4_models_onnx/table/pp-lcnet_x1_0_table_cls.onnx", "mineru-4_models_onnx/table/slanet-plus.onnx",
                "mineru-4_models_onnx/table/unet.onnx", "mineru-4_models_onnx/manifest.json",
                "mineru2.5-pro-2605-1.2b-gguf/.mineru_complete", "mineru2.5-pro-2605-1.2b-gguf/mineru2.5-pro-2605-1.2b-q8_0.gguf",
                "mineru2.5-pro-2605-1.2b-gguf/mmproj-mineru2.5-pro-2605-1.2b-q8_0.gguf", "runtime-models.json" })
                if (leaf == model) return true;
            return false;
        }
        internal static bool PublicProgramPath(string path)
        {
            string value = Package.EntryPath(path).TrimEnd('/').ToLowerInvariant();
            if (UninstallRegistration.Protected(value)) return false;
            if (value == "deepsteam.exe" || value == "uninstall-deepsteam.exe" || value.StartsWith(".deepsteam-")) return false;
            bool factorySdkCode = FactorySdkCode(value);
            foreach (string segment in value.Split('/'))
                if (segment == ".env" || segment.StartsWith(".env.") || (segment == "credentials" && !factorySdkCode) || segment == "secrets" ||
                    segment == "auth.json" || segment == "tokens.json" || segment == "account.json" || segment == "accounts.json" ||
                    (segment == "workspaces" && !factorySdkCode) || segment == "user-data" || segment == "userdata" || segment == "session-store") return false;
            bool publicCaBundle = value == "runtime/mineru/lib/site-packages/certifi/cacert.pem";
            if (value.EndsWith(".sqlite") || value.EndsWith(".db") || (value.EndsWith(".pem") && !publicCaBundle) || value.EndsWith(".key")) return false;
            if (FactoryMineruModel(value)) return true;
            if (value == "reports/demo-lesson-video.mp4" || value == "reports/usability-repair-manifest.json") return true;
            foreach (string file in new string[] { "main.cjs", "preload.cjs", "bilibili.cjs", "policy.cjs", "transport.cjs", "storage-migration.cjs", "oauth-placeholder.cjs", "starting.html", "package.json" })
                if (value == "desktop/" + file) return true;
            foreach (string prefix in new string[] { "portal/", "integration/", "scripts/", "installer/", "licenses/", "upstream/",
                "runtime/python/", "runtime/deeptutor-packages/", "runtime/native-frontends/", "runtime/openmaic-standalone/",
                "runtime/desktop/", "runtime/harness/", "runtime/node/", "runtime/mineru/", "runtime/pglite/", "runtime/render-service/", "demo/" })
                if (value.StartsWith(prefix, StringComparison.Ordinal)) return true;
            return value == "release.md" || value == "release-identity.json" || value == "local-build-info.json" || value == "guide.md" || value == "user-guide.txt" || value == "agents.md" || value == "package-manifest.json" || value == "public-source-manifest.json" || value == "requirements-demo.txt" || value == "runtime/native-frontend.json" || value == "runtime/openmaic-frontend.json" ||
                value == "runtime/harness-runtime.json" || value == "readme.md" || value == "requirements.txt" ||
                value == "pyproject.toml" || value == "notice.md" || value == "license";
        }
        internal static string Serialize(object value)
        {
            Assembly assembly = Assembly.Load("System.Web.Extensions, Version=4.0.0.0, Culture=neutral, PublicKeyToken=31bf3856ad364e35");
            Type type = assembly.GetType("System.Web.Script.Serialization.JavaScriptSerializer", true);
            object serializer = Activator.CreateInstance(type);
            type.GetProperty("MaxJsonLength").SetValue(serializer, 64 * 1024 * 1024, null);
            return (string)type.GetMethod("Serialize", new Type[] { typeof(object) }).Invoke(serializer, new object[] { value });
        }
        internal static void Report(string path, object value, string root)
        {
            string full = Path.GetFullPath(path);
            if (!Path.IsPathRooted(path) || !full.EndsWith(".json", StringComparison.OrdinalIgnoreCase) || UninstallRegistration.Under(full, root))
                throw new IOException("Write the verification report to an explicit JSON file outside the program directory.");
            UninstallRegistration.PlainPath(full);
            File.WriteAllText(full, Serialize(value), new UTF8Encoding(false));
        }
        internal static string Shortcut(UninstallContext context)
        {
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "DeepSteam-" + context.Id.Substring(0, 8), "Uninstall DeepSteam.lnk");
        }
        internal static void Check(string root, string report)
        {
            UninstallContext context = UninstallRegistration.Verify(root);
            VerifyBootstrap(context);
            foreach (string relative in new string[] { "DeepSteam.exe", "Uninstall-DeepSteam.exe" })
            {
                UninstallFile row = context.Files.Find(delegate(UninstallFile item) { return String.Equals(item.Path, relative, StringComparison.OrdinalIgnoreCase); });
                string file = UninstallRegistration.Child(context.Root, relative);
                if (row == null || !File.Exists(file) || new FileInfo(file).Length != row.Bytes || UninstallRegistration.Sha(file) != row.Hash)
                    throw new IOException("The uninstall entry does not match its registration. Uninstallation was not performed.");
            }
            using (RegistryKey key = Registry.CurrentUser.OpenSubKey(UninstallRegistration.RegistryName(context.Id)))
                if ((string)key.GetValue("DisplayVersion") != context.Version ||
                    (string)key.GetValue("UninstallString") != InstallerForm.Quote(Path.Combine(context.Root, "Uninstall-DeepSteam.exe")))
                    throw new IOException("The Windows uninstall entry or version is out of sync.");
            string shortcut = Shortcut(context); UninstallRegistration.PlainPath(shortcut);
            if (!File.Exists(shortcut)) throw new IOException("The Start menu uninstall entry is missing.");
            string target, arguments;
            ShellLink.Read(shortcut, out target, out arguments);
            if (!String.Equals(target, Path.Combine(context.Root, "Uninstall-DeepSteam.exe"), StringComparison.OrdinalIgnoreCase) || arguments != "")
                throw new IOException("The Start menu uninstall entry points to the wrong destination.");
            Report(report, new { passed = true, version = context.Version, root = context.Root, installation_id = context.Id,
                registered_files = context.Files.Count, registered_links = context.Links.Count, data_roots = context.DataRoots.Count,
                shortcut = shortcut, defaults_preserve_data = true, program_files_deleted = 0, data_files_deleted = 0,
                services_stopped = false, real_model_calls = 0 }, context.Root);
        }
        internal static void VerifyBootstrap(UninstallContext context)
        {
            string file = UninstallRegistration.Child(context.Root, "Uninstall-DeepSteam.exe");
            UninstallRegistration.PlainPath(file);
            UninstallFile row = context.Files.Find(delegate(UninstallFile item) { return item.Path == "Uninstall-DeepSteam.exe"; });
            if (!File.Exists(file) || new FileInfo(file).Length > 4 * 1024 * 1024)
                throw new IOException(SetupText.T("err.oldUninstallerFormat"));
            if (row == null || new FileInfo(file).Length != row.Bytes || UninstallRegistration.Sha(file) != row.Hash)
                throw new IOException(SetupText.T("err.uninstallerMismatch"));
        }
        internal static void Refresh(string root, string receiptPath, string receiptHash, string report, bool dryRun)
        {
            if (!dryRun) RecoverRefresh(root, receiptPath, receiptHash);
            UninstallContext previous = UninstallRegistration.Verify(root); root = previous.Root;
            if (!Regex.IsMatch(receiptHash ?? "", "^[a-f0-9]{64}$") || UninstallRegistration.Sha(receiptPath) != receiptHash)
                throw new IOException("Update receipt verification failed. The uninstall manifest was not expanded.");
            Dictionary<string, object> receipt = (Dictionary<string, object>)UninstallRegistration.Json(receiptPath);
            string kind = receipt["kind"] as string;
            bool repairEntriesOnly = kind == "deepsteam-uninstall-repair-entries-v1";
            if ((!repairEntriesOnly && kind != "deepsteam-uninstall-update-v1") ||
                !String.Equals(UninstallRegistration.Root((string)receipt["root"]), root, StringComparison.OrdinalIgnoreCase) ||
                (string)receipt["installation_id"] != previous.Id ||
                (string)receipt["previous_manifest_sha256"] != UninstallRegistration.Sha(previous.Manifest) ||
                (string)receipt["target_version"] != Program.Version ||
                (string)receipt["updater_sha256"] != UninstallRegistration.Sha(Application.ExecutablePath))
                throw new IOException("The update receipt does not match this installation, version, or updater.");
            if (UninstallRegistration.Under(Application.ExecutablePath, root) || new FileInfo(Application.ExecutablePath).Length > 4 * 1024 * 1024)
                throw new IOException("Use a verified small updater outside the program directory.");
            // Snapshot the receipt bytes as well as its caller-pinned digest;
            // any changed input during validation aborts before mutation.
            UninstallContext next = new UninstallContext { Root = root, Id = previous.Id, Version = Program.Version, Manifest = previous.Manifest };
            Dictionary<string, UninstallFile> files = new Dictionary<string, UninstallFile>(StringComparer.OrdinalIgnoreCase);
            foreach (UninstallFile row in previous.Files) files.Add(row.Path, row);
            HashSet<string> additions = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (repairEntriesOnly) ValidateEntryRepair(previous, receipt);
            foreach (object raw in (object[])receipt["files"])
            {
                Dictionary<string, object> row = (Dictionary<string, object>)raw;
                string name = Package.EntryPath((string)row["path"]).TrimEnd('/'), hash = (string)row["sha256"];
                long bytes = Convert.ToInt64(row["bytes"]);
                if (!PublicProgramPath(name) || !additions.Add(name) || bytes < 0 || !Regex.IsMatch(hash ?? "", "^[a-f0-9]{64}$"))
                    throw new IOException("The update receipt contains a duplicate, data, credential, or non-program path.");
                string file = UninstallRegistration.Child(root, name); UninstallRegistration.PlainPath(file);
                if (!File.Exists(Package.Extended(file)) || new FileInfo(Package.Extended(file)).Length != bytes || UninstallRegistration.Sha(file) != hash)
                    throw new IOException("The deployed program does not match the update receipt: " + name);
                files[name] = new UninstallFile { Path = name, Hash = hash, Bytes = bytes };
            }
            if (!repairEntriesOnly && additions.Count == 0) throw new IOException("An empty update manifest cannot be used to register again.");
            foreach (UninstallFile row in files.Values) next.Files.Add(row);
            next.Links.AddRange(previous.Links); next.DataRoots.AddRange(previous.DataRoots);
            object requestedLinks;
            if (receipt.TryGetValue("links", out requestedLinks))
            {
                object[] values = requestedLinks as object[];
                if (values == null || repairEntriesOnly && values.Length != 0)
                    throw new IOException("Dependency links require a program-only update receipt.");
                HashSet<string> names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                foreach (object raw in values)
                {
                    Dictionary<string, object> row = raw as Dictionary<string, object>;
                    if (row == null || row.Count != 2 || !row.ContainsKey("path") || !row.ContainsKey("target"))
                        throw new IOException("Invalid dependency-link record.");
                    string name = Package.EntryPath((string)row["path"]).TrimEnd('/');
                    string target = Package.EntryPath((string)row["target"]).TrimEnd('/');
                    if (!PublicProgramPath(name) || !PublicProgramPath(target) || !names.Add(name) || files.ContainsKey(name) ||
                        !name.StartsWith("runtime/openmaic-standalone/node_modules/", StringComparison.Ordinal) ||
                        !target.StartsWith("runtime/openmaic-standalone/", StringComparison.Ordinal) ||
                        !files.ContainsKey(target + "/package.json"))
                        throw new IOException("Dependency link is outside the reviewed packaged program.");
                    VerifyProgramLink(root, name, target);
                    UninstallLink existing = next.Links.Find(delegate(UninstallLink item) { return String.Equals(item.Path, name, StringComparison.OrdinalIgnoreCase); });
                    if (existing != null && !String.Equals(existing.Target, target, StringComparison.OrdinalIgnoreCase))
                        throw new IOException("An existing dependency link cannot be redirected by this update.");
                    if (existing == null) next.Links.Add(new UninstallLink { Path = name, Target = target });
                }
            }
            next.WorkspaceSnapshotReady = previous.WorkspaceSnapshotReady;
            next.WorkspaceSnapshot.AddRange(previous.WorkspaceSnapshot);
            // No on-disk backup of the installation or learning data is made.
            // Only four small program metadata/binary objects are held in memory
            // while committing the version and inventory together.
            string[] ownNames = new string[] { "DeepSteam.exe", "Uninstall-DeepSteam.exe", Program.InstalledMarker };
            Dictionary<string, byte[]> originals = new Dictionary<string, byte[]>();
            foreach (string relative in ownNames)
            {
                string file = UninstallRegistration.Child(root, relative); UninstallRegistration.PlainPath(file);
                if (!File.Exists(file) || new FileInfo(file).Length > 4 * 1024 * 1024) throw new IOException("The program entry is missing or has an unexpected size.");
                originals.Add(relative, File.ReadAllBytes(file));
            }
            Report(report, new { passed = true, dry_run = dryRun, previous_version = previous.Version, version = next.Version,
                root = root, installation_id = previous.Id, prior_files = previous.Files.Count, reviewed_update_files = additions.Count,
                repair_entries_only = repairEntriesOnly,
                merged_files = next.Files.Count, retained_data_roots = next.DataRoots.Count, directory_scan_used = false, applied = false,
                data_files_changed = 0, services_stopped = false, real_model_calls = 0 }, root);
            if (dryRun) return;
            if (UninstallRegistration.Sha(receiptPath) != receiptHash || UninstallRegistration.Sha(previous.Manifest) != (string)receipt["previous_manifest_sha256"])
                throw new IOException("Update inputs changed during verification. Registration was not updated.");
            if (repairEntriesOnly) ValidateEntryRepair(previous, receipt);
            byte[] markerBytes = new UTF8Encoding(false).GetBytes("DeepSteam " + next.Version + "\r\n" + DateTime.UtcNow.ToString("o"));
            byte[] updaterBytes = File.ReadAllBytes(Application.ExecutablePath);
            foreach (string relative in ownNames)
            {
                byte[] bytes = relative == Program.InstalledMarker ? markerBytes : updaterBytes;
                next.Files.RemoveAll(delegate(UninstallFile row) { return String.Equals(row.Path, relative, StringComparison.OrdinalIgnoreCase); });
                next.Files.Add(new UninstallFile { Path = relative, Hash = BytesHash(bytes), Bytes = bytes.Length });
            }
            string journalPath = receiptPath + ".ownership-journal.json";
            List<object> journalFiles = new List<object>();
            foreach (string relative in ownNames)
                journalFiles.Add(new { path = relative, before_file = WriteJournalSnapshot(journalPath, relative, originals[relative]), before_sha = BytesHash(originals[relative]),
                    after_sha = BytesHash(relative == Program.InstalledMarker ? markerBytes : updaterBytes) });
            byte[] oldManifest = File.ReadAllBytes(previous.Manifest);
            journalFiles.Add(new { path = UninstallRegistration.ManifestName, before_file = WriteJournalSnapshot(journalPath, UninstallRegistration.ManifestName, oldManifest), before_sha = BytesHash(oldManifest),
                after_sha = BytesHash(new UTF8Encoding(false).GetBytes(UninstallRegistration.ManifestText(next))) });
            Dictionary<string, object> journal = new Dictionary<string, object> {
                { "root", root }, { "id", previous.Id }, { "receipt_sha256", receiptHash },
                { "updater_sha256", BytesHash(updaterBytes) }, { "format", "external-snapshots-v1" }, { "status", "prepared" }, { "files", journalFiles.ToArray() } };
            UninstallRegistration.AtomicBytes(journalPath, new UTF8Encoding(false).GetBytes(Serialize(journal)));
            try
            {
                foreach (string relative in ownNames)
                {
                    string file = UninstallRegistration.Child(root, relative);
                    if (relative == Program.InstalledMarker)
                        UninstallRegistration.AtomicBytes(file, markerBytes);
                    else UninstallRegistration.AtomicBytes(file, updaterBytes);
#if DEEPSTEAM_REVIEW_TEST
                    ReviewFaults.AfterWrite(relative);
#endif
                    next.Files.RemoveAll(delegate(UninstallFile row) { return String.Equals(row.Path, relative, StringComparison.OrdinalIgnoreCase); });
                    next.Files.Add(new UninstallFile { Path = relative, Hash = UninstallRegistration.Sha(file), Bytes = new FileInfo(file).Length });
                }
                UninstallRegistration.Write(next);
                UninstallRegistration.CreateUninstallShortcut(root);
                Check(root, report);
                journal["status"] = "committed";
                UninstallRegistration.AtomicBytes(journalPath, new UTF8Encoding(false).GetBytes(Serialize(journal)));
            }
            catch
            {
                foreach (KeyValuePair<string, byte[]> item in originals)
                    UninstallRegistration.AtomicBytes(UninstallRegistration.Child(root, item.Key), item.Value);
                UninstallRegistration.Write(previous);
                journal["status"] = "rolled_back";
                UninstallRegistration.AtomicBytes(journalPath, new UTF8Encoding(false).GetBytes(Serialize(journal)));
                throw;
            }
        }
        private static string BytesHash(byte[] bytes)
        {
            using (SHA256 sha = Package.CreateSha256()) return BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant();
        }
        private static string JournalSnapshotPath(string journalPath, string name)
        {
            if (name != "DeepSteam.exe" && name != "Uninstall-DeepSteam.exe" && name != Program.InstalledMarker && name != UninstallRegistration.ManifestName)
                throw new IOException("Invalid ownership snapshot name.");
            string file = Path.Combine(Path.GetFullPath(journalPath) + ".snapshots", name);
            UninstallRegistration.PlainPath(file);
            return file;
        }
        internal static string WriteJournalSnapshot(string journalPath, string name, byte[] bytes)
        {
            // Keep large rollback bytes out of JSON/Base64: even a valid 64 MiB
            // manifest could exceed the JSON bound and require huge strings.
            string file = JournalSnapshotPath(journalPath, name);
            long limit = name == UninstallRegistration.ManifestName ? 64L * 1024 * 1024 : 4L * 1024 * 1024;
            if (bytes.LongLength > limit) throw new IOException("Ownership snapshot exceeds its bounded size.");
            Directory.CreateDirectory(Path.GetDirectoryName(file));
            if (File.Exists(file))
            {
                if (UninstallRegistration.Sha(file) != BytesHash(bytes)) throw new IOException("An unrelated rollback snapshot already exists.");
            }
            else UninstallRegistration.AtomicBytes(file, bytes);
            return name;
        }
        internal static byte[] ReadJournalSnapshot(string journalPath, Dictionary<string, object> row)
        {
            string name = (string)row["path"];
            string file = JournalSnapshotPath(journalPath, name);
            object reference;
            byte[] bytes;
            if (row.TryGetValue("before_file", out reference))
            {
                if ((string)reference != name) throw new IOException("Ownership snapshot points outside its transaction.");
                long limit = name == UninstallRegistration.ManifestName ? 64L * 1024 * 1024 : 4L * 1024 * 1024;
                if (!File.Exists(file) || new FileInfo(file).Length > limit) throw new IOException("Invalid ownership snapshot size.");
                bytes = File.ReadAllBytes(file);
            }
            else bytes = Convert.FromBase64String((string)row["before"]); // Existing transaction compatibility.
            if (BytesHash(bytes) != (string)row["before_sha"]) throw new IOException("Ownership recovery bytes failed validation.");
            return bytes;
        }
        private static void RecoverRefresh(string root, string receiptPath, string receiptHash)
        {
            string journalPath = receiptPath + ".ownership-journal.json";
            if (!File.Exists(journalPath)) return;
            Dictionary<string, object> journal = (Dictionary<string, object>)UninstallRegistration.Json(journalPath);
            if ((string)journal["status"] != "prepared") return;
            root = UninstallRegistration.Root(root);
            if (!String.Equals((string)journal["root"], root, StringComparison.OrdinalIgnoreCase) ||
                (string)journal["receipt_sha256"] != receiptHash || UninstallRegistration.Sha(receiptPath) != receiptHash ||
                (string)journal["updater_sha256"] != UninstallRegistration.Sha(Application.ExecutablePath))
                throw new IOException("Pending ownership transaction does not match this updater and receipt.");
            HashSet<string> allowed = new HashSet<string>(new string[] { "DeepSteam.exe", "Uninstall-DeepSteam.exe", Program.InstalledMarker, UninstallRegistration.ManifestName });
            object[] files = (object[])journal["files"];
            if (files.Length != allowed.Count) throw new IOException("Invalid ownership recovery inventory.");
            Dictionary<string, byte[]> snapshots = new Dictionary<string, byte[]>();
            foreach (object raw in files)
            {
                Dictionary<string, object> row = (Dictionary<string, object>)raw;
                string name = (string)row["path"];
                if (!allowed.Remove(name))
                    throw new IOException("Ownership recovery bytes failed validation.");
                snapshots.Add(name, ReadJournalSnapshot(journalPath, row));
                string path = UninstallRegistration.Child(root, name); UninstallRegistration.PlainPath(path);
                string hash = UninstallRegistration.Sha(path);
                if (hash != (string)row["before_sha"] && hash != (string)row["after_sha"])
                    throw new IOException("An unrelated edit prevents ownership recovery: " + name);
            }
            foreach (object raw in files)
            {
                Dictionary<string, object> row = (Dictionary<string, object>)raw;
                UninstallRegistration.AtomicBytes(UninstallRegistration.Child(root, (string)row["path"]), snapshots[(string)row["path"]]);
            }
            UninstallContext previous = UninstallRegistration.Read(root, (string)journal["id"], UninstallRegistration.Sha(Path.Combine(root, UninstallRegistration.ManifestName)));
            UninstallRegistration.Write(previous);
            journal["status"] = "rolled_back";
            UninstallRegistration.AtomicBytes(journalPath, new UTF8Encoding(false).GetBytes(Serialize(journal)));
        }
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "CreateFileW")]
        private static extern SafeFileHandle OpenLinkDirectory(string name, uint access, uint share, IntPtr security, uint creation, uint flags, IntPtr template);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "GetFinalPathNameByHandleW")]
        private static extern uint FinalLinkDirectory(SafeFileHandle handle, StringBuilder path, uint size, uint flags);
        private static void VerifyProgramLink(string root, string name, string target)
        {
            string link = UninstallRegistration.Child(root, name), expected = UninstallRegistration.Child(root, target);
            UninstallRegistration.PlainPath(Path.GetDirectoryName(link));
            UninstallRegistration.PlainPath(expected);
            if (!Directory.Exists(expected) || !Directory.Exists(link) ||
                (File.GetAttributes(Package.Extended(link)) & FileAttributes.ReparsePoint) == 0)
                throw new IOException("A reviewed packaged dependency link is missing.");
            using (SafeFileHandle handle = OpenLinkDirectory(Package.Extended(link), 0, 7, IntPtr.Zero, 3, 0x02000000, IntPtr.Zero))
            {
                if (handle.IsInvalid) throw new IOException("A dependency link could not be verified.");
                StringBuilder resolved = new StringBuilder(32768);
                uint count = FinalLinkDirectory(handle, resolved, (uint)resolved.Capacity, 0);
                if (count == 0 || count >= resolved.Capacity) throw new IOException("A dependency link could not be resolved.");
                string final = resolved.ToString();
                if (final.StartsWith(@"\\?\", StringComparison.Ordinal)) final = final.Substring(4);
                if (!String.Equals(final.TrimEnd('\\'), expected.TrimEnd('\\'), StringComparison.OrdinalIgnoreCase))
                    throw new IOException("A dependency link points outside its reviewed target.");
            }
        }
        private static void ValidateEntryRepair(UninstallContext previous, Dictionary<string, object> receipt)
        {
            // This separate receipt repairs surviving entry points after a
            // late interrupted uninstall. It cannot add program ownership,
            // recreate missing entries, or authorize any user/data file.
            object rawFiles, rawEntries;
            if (!receipt.TryGetValue("files", out rawFiles) || !(rawFiles is object[]) || ((object[])rawFiles).Length != 0 ||
                !receipt.TryGetValue("entries", out rawEntries) || !(rawEntries is object[]) || ((object[])rawEntries).Length != 2)
                throw new IOException("An entry-repair receipt must contain only the two original entries and no additional program files.");
            HashSet<string> names = new HashSet<string>(StringComparer.Ordinal);
            foreach (object raw in (object[])rawEntries)
            {
                Dictionary<string, object> row = raw as Dictionary<string, object>;
                if (row == null || row.Count != 3 || !row.ContainsKey("path") || !row.ContainsKey("sha256") || !row.ContainsKey("bytes"))
                    throw new IOException("An entry-repair record has an invalid format.");
                string name = row["path"] as string, hash = row["sha256"] as string;
                if ((name != "DeepSteam.exe" && name != "Uninstall-DeepSteam.exe") || !names.Add(name))
                    throw new IOException("Entry repair can only verify the two distinct, explicit original entries.");
                long bytes = Convert.ToInt64(row["bytes"]);
                UninstallFile owned = previous.Files.Find(delegate(UninstallFile file) { return file.Path == name; });
                if (owned == null || owned.Hash != hash || owned.Bytes != bytes || bytes <= 0 || bytes > 4 * 1024 * 1024)
                    throw new IOException("The entry-repair receipt does not match the previous trusted ownership.");
                string path = UninstallRegistration.Child(previous.Root, name); UninstallRegistration.PlainPath(path);
                if (new FileInfo(Package.Extended(path)).Length != bytes || UninstallRegistration.Sha(path) != hash)
                    throw new IOException("The previous entry is missing or changed. The file was not overwritten: " + name);
            }
        }
    }

    internal sealed class UninstallWindowLease : IDisposable
    {
        private readonly Mutex mutex;
        private EventWaitHandle activate;
        private RegisteredWaitHandle waiter;
        internal readonly bool Owner;
        internal UninstallWindowLease(string id)
        {
            if (!Regex.IsMatch(id ?? "", "^[a-f0-9]{32}$")) throw new IOException("The uninstall window identity is invalid.");
            string prefix = @"Local\DeepSteam-Uninstall-" + id;
            mutex = new Mutex(false, prefix);
            try { Owner = mutex.WaitOne(0); }
            catch (AbandonedMutexException) { Owner = true; }
            if (Owner) activate = new EventWaitHandle(false, EventResetMode.AutoReset, prefix + "-Activate");
            else
            {
                try { using (EventWaitHandle existing = EventWaitHandle.OpenExisting(prefix + "-Activate")) existing.Set(); }
                catch (WaitHandleCannotBeOpenedException) { } // Owner is still opening its window.
            }
        }
        internal void Attach(Form form)
        {
            if (!Owner) throw new InvalidOperationException("Only the owning worker may attach its window.");
            waiter = ThreadPool.RegisterWaitForSingleObject(activate, delegate(object state, bool timeout)
            {
                if (form.IsDisposed || !form.IsHandleCreated) return;
                try { form.BeginInvoke(new Action(delegate {
                    if (form.IsDisposed) return;
                    if (form.WindowState == FormWindowState.Minimized) form.WindowState = FormWindowState.Normal;
                    form.Show(); form.Activate(); form.BringToFront();
                })); }
                catch (InvalidOperationException) { }
            }, null, Timeout.Infinite, false);
        }
        public void Dispose()
        {
            if (waiter != null) waiter.Unregister(null);
            if (activate != null) activate.Dispose();
            if (Owner) mutex.ReleaseMutex();
            mutex.Dispose();
        }
    }

    internal static class Uninstaller
    {
        internal static bool IsUninstaller(string path) { return String.Equals(Path.GetFileName(path), "Uninstall-DeepSteam.exe", StringComparison.OrdinalIgnoreCase); }
        internal static string ResolveRoot(string[] args, string executable)
        {
            if (args.Length == 3 && args[0] == "--uninstall-worker") return UninstallRegistration.Root(args[1]);
            string root = UninstallRegistration.Root(Path.GetDirectoryName(executable));
            if (args.Length == 2 && args[0] == "--uninstall-from-desktop")
            {
                if (!String.Equals(root, UninstallRegistration.Root(args[1]), StringComparison.OrdinalIgnoreCase))
                    throw new IOException("The desktop and uninstaller installation directories do not match. No files were deleted.");
            }
            else if (!(args.Length == 0 || (args.Length == 1 && args[0] == "--uninstall")))
                throw new IOException("The uninstall entry arguments are invalid. No files were deleted.");
            return root;
        }

        internal static string FailureMessage(string message)
        {
            if (message == "No Windows uninstall registration was found for the current account. No files were deleted.")
                return SetupText.T("uninstall.fail.noRegistration");
            if (message == "The Windows uninstall identity does not match this installation. No files were deleted.")
                return SetupText.T("uninstall.fail.identity");
            if (message == "The installation directory does not match the Windows registration. No files were deleted.")
                return SetupText.T("uninstall.fail.directory");
            if (message == "No trusted registration was found for this installation. No files were deleted.")
                return SetupText.T("uninstall.fail.untrusted");
            if (message == "The desktop and uninstaller installation directories do not match. No files were deleted.")
                return SetupText.T("uninstall.fail.mismatchedWindow");
            if (message == "The uninstall manifest was modified or is incomplete. No files were deleted.")
                return SetupText.T("uninstall.fail.manifest");
            return SetupText.F("uninstall.fail.generic", message);
        }

        private static string RecordFailure(string root, string[] args, Exception error)
        {
            try
            {
                var report = new Dictionary<string, object>();
                report["time_utc"] = DateTime.UtcNow.ToString("o"); report["version"] = Program.Version;
                report["executable"] = Application.ExecutablePath; report["resolved_root"] = root;
                report["entry"] = args.Length > 0 ? args[0] : "installed-executable"; report["error"] = error.Message;
                report["windows_user_sid"] = System.Security.Principal.WindowsIdentity.GetCurrent().User.Value;
                if (root != null)
                {
                    string marker = Path.Combine(root, UninstallRegistration.IdName);
                    if (File.Exists(marker) && new FileInfo(marker).Length <= 64)
                    {
                        UninstallRegistration.PlainPath(marker); string id = File.ReadAllText(marker).Trim();
                        if (Regex.IsMatch(id, "^[a-f0-9]{32}$"))
                        {
                            report["installation_id"] = id;
                            using (RegistryKey key = Registry.CurrentUser.OpenSubKey(UninstallRegistration.RegistryName(id)))
                            {
                                report["registration_exists"] = key != null;
                                if (key != null) { report["registered_root"] = key.GetValue("InstallLocation") as string; report["registered_id"] = key.GetValue("InstallationId") as string; }
                            }
                        }
                    }
                }
                string folder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "DeepSteam", "InstallerLogs");
                UninstallRegistration.Root(folder); Directory.CreateDirectory(folder);
                string file = Path.Combine(folder, "uninstall-" + DateTime.UtcNow.ToString("yyyyMMdd-HHmmss") + "-" + Guid.NewGuid().ToString("N") + ".json");
                File.WriteAllText(file, UninstallUpgrade.Serialize(report), new UTF8Encoding(false)); return file;
            }
            catch { return null; }
        }
        internal static int Open(string[] args)
        {
            string root = null;
            try
            {
                bool worker = args.Length == 3 && args[0] == "--uninstall-worker";
                root = ResolveRoot(args, Application.ExecutablePath);
                UninstallContext context = UninstallRegistration.Verify(root);
                if (worker && args[2] != context.Id) throw new IOException("The uninstall worker identity is invalid.");
                if (!worker)
                {
                    string temporary = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Temp", "DeepSteam-Uninstall", Guid.NewGuid().ToString("N"));
                    UninstallRegistration.Root(temporary);
                    if (UninstallRegistration.Under(temporary, root)) throw new IOException("The temporary uninstall directory cannot be inside the program directory.");
                    Directory.CreateDirectory(temporary);
                    string copy = Path.Combine(temporary, "Uninstall-DeepSteam.exe");
                    string source = Path.Combine(root, "Uninstall-DeepSteam.exe");
                    UninstallUpgrade.VerifyBootstrap(context);
                    File.Copy(source, copy, false);
                    Process.Start(new ProcessStartInfo { FileName = copy, Arguments = "--uninstall-worker " + InstallerForm.Quote(root) + " " + context.Id,
                        WorkingDirectory = temporary, UseShellExecute = false });
                    return 0;
                }
                // The temporary worker owns singleton lifetime; its installed
                // bootstrap deliberately exits so it never locks removal.
                using (UninstallWindowLease lease = new UninstallWindowLease(context.Id))
                {
                    if (lease.Owner)
                    {
                        Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
                        using (UninstallForm form = new UninstallForm(context))
                        {
                            form.Shown += delegate { lease.Attach(form); };
                            Application.Run(form);
                        }
                    }
                }
                ScheduleTemporaryCleanup();
                return 0;
            }
            catch (Exception ex)
            {
                string report = RecordFailure(root, args, ex);
                string message = FailureMessage(ex.Message);
                if (report != null) message += "\r\n\r\n" + SetupText.F("uninstall.diagnostics", report);
                SetupDialog.ShowWarning(null, message, SetupText.T("uninstall.notFinishedTitle")); return 1;
            }
        }
        private static void ScheduleTemporaryCleanup()
        {
            // Small temporary bootstrap files only. This helper never traverses
            // the installation or data directory, and uses one native shell.
            string executable = Application.ExecutablePath;
            string folder = Path.GetDirectoryName(executable);
            string expectedParent = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Temp", "DeepSteam-Uninstall");
            if (!String.Equals(Path.GetDirectoryName(folder), expectedParent, StringComparison.OrdinalIgnoreCase) || !Regex.IsMatch(Path.GetFileName(folder), "^[a-f0-9]{32}$")) return;
            UninstallRegistration.Root(folder);
            string helper = Path.Combine(folder, "cleanup.ps1");
            string script = "$ErrorActionPreference = 'Stop'\r\n" +
                "$taskFolder = '" + folder.Replace("'", "''") + "'\r\n" +
                "$taskExecutable = '" + executable.Replace("'", "''") + "'\r\n" +
                "$taskSelf = '" + helper.Replace("'", "''") + "'\r\n" +
                "$taskPid = " + Process.GetCurrentProcess().Id + "\r\n" +
                "$taskCreated = '" + Process.GetCurrentProcess().StartTime.ToUniversalTime().ToString("o") + "'\r\n" +
                "if ([IO.Path]::GetFullPath($taskExecutable) -ne (Join-Path $taskFolder 'Uninstall-DeepSteam.exe')) { exit 1 }\r\n" +
                "if ([IO.Path]::GetFullPath($taskSelf) -ne (Join-Path $taskFolder 'cleanup.ps1')) { exit 1 }\r\n" +
                "$taskParent = Get-Item -LiteralPath $taskFolder\r\n" +
                "if (($taskParent.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { exit 1 }\r\n" +
                "$taskAncestor = $taskParent\r\n" +
                "while ($taskAncestor) { if (($taskAncestor.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { exit 1 }; $taskAncestor = $taskAncestor.Parent }\r\n" +
                "$taskProcess = Get-Process -Id $taskPid -ErrorAction SilentlyContinue\r\n" +
                "if ($taskProcess -and $taskProcess.StartTime.ToUniversalTime().ToString('o') -eq $taskCreated) { $taskProcess.WaitForExit() }\r\n" +
                "foreach ($taskFile in @($taskExecutable, $taskSelf)) {\r\n" +
                "  if (Test-Path -LiteralPath $taskFile) { $taskItem = Get-Item -LiteralPath $taskFile; if (($taskItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { exit 1 }; Remove-Item -LiteralPath $taskFile -Force }\r\n" +
                "}\r\n" +
                "if ((Get-ChildItem -LiteralPath $taskFolder -Force | Measure-Object).Count -eq 0) { Remove-Item -LiteralPath $taskFolder }\r\n";
            File.WriteAllText(helper, script, new UTF8Encoding(true));
            Process.Start(new ProcessStartInfo { FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "WindowsPowerShell", "v1.0", "powershell.exe"),
                Arguments = "-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File " + InstallerForm.Quote(helper),
                WorkingDirectory = expectedParent, UseShellExecute = false, CreateNoWindow = true });
        }
    }

    // A progress event describes observed work, never a timer-generated percentage.
    internal sealed class UninstallProgress
    {
        internal int RunId;
        internal string Phase, Message;
        internal long Completed, Attempted, Total = -1, Pending, Retained, BytesRead, ElapsedMilliseconds;
        internal double? EtaMinimumSeconds, EtaMaximumSeconds;
        internal int? Percent { get { return Total > 0 ? (int?)Math.Min(100, Math.Floor(100.0 * Completed / Total)) : null; } }
    }
    internal sealed class UninstallProgressReporter
    {
        private readonly Action<UninstallProgress> publish;
        private readonly Func<long> clock;
        private readonly long started;
        private readonly int runId;
        private long lastPublished = -1000, lastRateTime, lastRateCompleted, lastAdvance;
        private readonly Queue<double> rates = new Queue<double>();
        private string phase = "verify", message = SetupText.T("uprog.verifyRegistration");
        private long completed, attempted, total = -1, pending, retained, bytes;
        internal UninstallProgressReporter(Action<UninstallProgress> sink, int run) : this(sink, run, ProductionClock()) { }
        internal UninstallProgressReporter(Action<UninstallProgress> sink, int run, Func<long> now)
        { publish = sink; runId = run; clock = now; started = clock(); lastRateTime = lastAdvance = started; }
        private static Func<long> ProductionClock() { Stopwatch watch = Stopwatch.StartNew(); return delegate { return watch.ElapsedMilliseconds; }; }
        internal void Phase(string value, string text, long count)
        { phase = value; message = text; total = count; completed = attempted = 0; rates.Clear(); lastRateTime = lastAdvance = clock(); lastRateCompleted = 0; Emit(true); }
        internal void Finalizing()
        { phase = "finalize"; message = SetupText.T("uprog.finalizing"); rates.Clear(); Emit(true); }
        internal void Counts(long done, long tried, long blocked, long kept)
        { if (done != completed) lastAdvance = clock(); completed = done; attempted = tried; pending = blocked; retained = kept; Emit(false); }
        internal void ReadBytes(int count) { bytes += count; Emit(false); }
        internal void Discovered(long count) { attempted = count; Emit(false); }
        internal void Waiting(string text) { message = text; rates.Clear(); lastRateTime = clock(); lastRateCompleted = completed; Emit(true); }
        internal void Complete()
        { if (pending != 0 || total < 1) throw new InvalidOperationException("Pending items remain. Uninstallation cannot be reported as complete."); completed = attempted = total; phase = "complete"; message = SetupText.T("uprog.complete"); Emit(true); }
        internal void Emit(bool force)
        {
            long now = clock(); if (!force && now - lastPublished < 200) return;
            if (phase == "remove" && now - lastRateTime >= 1000)
            {
                rates.Enqueue(1000.0 * (completed - lastRateCompleted) / (now - lastRateTime));
                while (rates.Count > 4) rates.Dequeue(); lastRateTime = now; lastRateCompleted = completed;
            }
            UninstallProgress value = new UninstallProgress { RunId = runId, Phase = phase, Message = message,
                Completed = completed, Attempted = attempted, Total = total, Pending = pending, Retained = retained,
                BytesRead = bytes, ElapsedMilliseconds = now - started };
            if (phase == "remove" && total > completed && pending == 0 && rates.Count >= 3 && now - lastAdvance < 1500)
            {
                double min = Double.MaxValue, max = 0; foreach (double rate in rates) { min = Math.Min(min, rate); max = Math.Max(max, rate); }
                if (min > 0 && max <= min * 2)
                {
                    value.EtaMinimumSeconds = Math.Max(1, Math.Floor((total - completed) / max * 0.8));
                    value.EtaMaximumSeconds = Math.Max(value.EtaMinimumSeconds.Value, Math.Ceiling((total - completed) / min * 1.2));
                }
            }
            lastPublished = now; if (publish != null) publish(value);
        }
    }

    internal sealed class UninstallForm : Form
    {
        private readonly UninstallContext context;
        private readonly CheckBox removeData = new SetupCheckBox();
        private readonly SetupButton start = new SetupButton { Primary = true, Danger = true };
        private readonly SetupButton cancel = new SetupButton();
        private readonly SetupHero hero = new SetupHero { Draining = true };
        private readonly SetupProgress progress = new SetupProgress();
        private readonly System.Windows.Forms.Timer animation = new System.Windows.Forms.Timer { Interval = 16 };
        private readonly Stopwatch motionClock = new Stopwatch();
        private double idleSince;
        private bool markShown, started;
        private readonly Label status = new Label();
        private readonly Label progressDetails = new Label();
        private readonly System.Windows.Forms.Timer progressRefresh = new System.Windows.Forms.Timer { Interval = 200 };
        private readonly object progressGate = new object();
        private UninstallProgress latestProgress;
        private UninstallProgress lastAppliedProgress;
        private long lastAppliedTicks;
        private int progressRun;
        private bool progressFinished;
        private bool busy;
        private readonly bool testNoDialog;
        internal string Failure;
        private bool finished;
        internal string TestFailureStack;
        internal UninstallForm(UninstallContext value) : this(value, false) { }
        internal UninstallForm(UninstallContext value, bool testNoDialogValue)
        {
            SuspendLayout();
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            testNoDialog = testNoDialogValue; context = value; Text = SetupText.T("uninstall.title"); SetupText.ApplyDirection(this);
            if (!testNoDialog) SetupWindowMotion.Prepare(this);
            AutoScaleDimensions = new SizeF(96F, 96F); AutoScaleMode = AutoScaleMode.Dpi;
            BackColor = SetupTheme.Paper; ForeColor = SetupTheme.Ink; Font = new Font(SetupText.FontName, 10);
            ClientSize = new Size(720, 700); MinimumSize = new Size(560, 400); StartPosition = FormStartPosition.CenterScreen;
            FormBorderStyle = FormBorderStyle.Sizable; MaximizeBox = true;

            TableLayoutPanel outer = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 2, Padding = new Padding(28), Margin = Padding.Empty };
            outer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            outer.RowStyles.Add(new RowStyle(SizeType.Percent, 100)); outer.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            Panel viewport = new Panel { Dock = DockStyle.Fill, AutoScroll = true, Margin = Padding.Empty, Name = "uninstall-scroll-body" };
            TableLayoutPanel body = new TableLayoutPanel { Dock = DockStyle.Top, AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink, ColumnCount = 1, Margin = Padding.Empty };
            body.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            hero.Dock = DockStyle.Top; hero.Height = 132; hero.Margin = new Padding(0, 0, 0, 6);
            Label title = TextBlock(SetupText.T("uninstall.title"), SetupTheme.Ink, 0, 18);
            title.Font = new Font(Font.FontFamily, 19, FontStyle.Bold);
            Label description = TextBlock(SetupText.T("uninstall.description"), SetupTheme.Ink, 0, 22);
            Label path = TextBlock(SetupText.F("uninstall.versionAndRoot", context.Version, context.Root), SetupTheme.Muted, 0, 22);
            TableLayoutPanel choice = new TableLayoutPanel { AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink, Dock = DockStyle.Top,
                ColumnCount = 2, Margin = new Padding(0, 0, 0, 20), Padding = new Padding(16), BackColor = SetupTheme.Panel };
            choice.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize)); choice.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            removeData.Text = ""; removeData.AutoSize = true; removeData.Checked = false; removeData.Margin = new Padding(0, 4, 12, 0);
            removeData.AccessibleName = SetupText.T("uninstall.removeData");
            Label choiceText = TextBlock(SetupText.T("uninstall.removeData"), SetupTheme.Ink, 0, 4);
            Label choiceHint = TextBlock(SetupText.T("uninstall.removeDataHint"), SetupTheme.Muted, 0, 0);
            choiceText.Cursor = Cursors.Hand; choiceText.Click += delegate { if (removeData.Enabled) removeData.Checked = !removeData.Checked; };
            choice.Controls.Add(removeData, 0, 0); choice.Controls.Add(choiceText, 1, 0); choice.Controls.Add(choiceHint, 1, 1);
            status.Text = SetupText.T("uninstall.confirmStatus"); status.ForeColor = SetupTheme.Muted;
            status.AutoSize = true; status.Dock = DockStyle.Top; status.Margin = new Padding(0, 0, 0, 12);
            body.Controls.Add(hero, 0, 0); body.Controls.Add(title, 0, 1); body.Controls.Add(description, 0, 2); body.Controls.Add(path, 0, 3); body.Controls.Add(choice, 0, 4); body.Controls.Add(status, 0, 5);
            viewport.Controls.Add(body); outer.Controls.Add(viewport, 0, 0);
            TableLayoutPanel footer = new TableLayoutPanel { Dock = DockStyle.Fill, AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink,
                ColumnCount = 1, Margin = new Padding(0, 16, 0, 0), Padding = Padding.Empty };
            footer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            progress.Dock = DockStyle.Top; progress.Height = 12; progress.Margin = new Padding(0, 0, 0, 12); progress.Style = ProgressBarStyle.Continuous;
            progress.Visible = false;
            animation.Tick += delegate { AnimateFrame(); };
            progressDetails.AutoSize = true; progressDetails.Dock = DockStyle.Top; progressDetails.ForeColor = SetupTheme.Muted;
            progressDetails.Margin = new Padding(0, 0, 0, 12); progressDetails.UseMnemonic = false;
            progressRefresh.Tick += delegate { FlushLatestProgress(); };
            FlowLayoutPanel actions = new FlowLayoutPanel { Dock = DockStyle.Fill, AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink,
                FlowDirection = FlowDirection.RightToLeft, WrapContents = true, Margin = Padding.Empty, Padding = Padding.Empty, Name = "uninstall-actions" };
            cancel.Text = SetupText.T("uninstall.cancel"); cancel.MinimumSize = new Size(100, 44); cancel.Margin = new Padding(0, 0, 12, 0); cancel.Click += delegate { if (!busy) Close(); };
            start.Text = SetupText.T("uninstall.title"); start.MinimumSize = new Size(160, 44); start.Margin = Padding.Empty;
            actions.Controls.Add(start); actions.Controls.Add(cancel);
            footer.Controls.Add(progressDetails, 0, 0); footer.Controls.Add(progress, 0, 1); footer.Controls.Add(actions, 0, 2); outer.Controls.Add(footer, 0, 1);
            Controls.Add(outer);
            // Width is constrained, height is measured from the actual font.
            // Long paths and high DPI text wrap; the footer never scrolls away.
            Action wrap = delegate {
                int width = Math.Max(180, viewport.ClientSize.Width - SystemInformation.VerticalScrollBarWidth - 2);
                foreach (Label label in new Label[] { title, description, path, status }) label.MaximumSize = new Size(width, 0);
                int inner = Math.Max(100, width - choice.Padding.Horizontal - removeData.Width - removeData.Margin.Horizontal - 12);
                choiceText.MaximumSize = new Size(inner, 0); choiceHint.MaximumSize = new Size(inner, 0);
                body.Width = width;
                // Before the start, the mark gives way in a low window so that the
                // choice about personal data stays in sight. Once work has begun
                // the mark stays, and the introduction makes room for the progress.
                int needed = hero.Height + hero.Margin.Vertical;
                foreach (Control row in new Control[] { title, description, path, choice, status })
                    needed += row.GetPreferredSize(new Size(width, 0)).Height + row.Margin.Vertical;
                bool fits = needed <= viewport.ClientSize.Height;
                if (!started) markShown = fits;
                hero.Visible = markShown; description.Visible = !started || !markShown || fits;
            };
            viewport.SizeChanged += delegate { wrap(); };
            Shown += delegate {
                ApplyDarkTitleBar();
                Rectangle work = Screen.FromControl(this).WorkingArea;
                MinimumSize = new Size(Math.Min(MinimumSize.Width, Math.Max(340, work.Width - 40)), Math.Min(MinimumSize.Height, Math.Max(300, work.Height - 40)));
                Size = new Size(Math.Min(Width, work.Width - 40), Math.Min(Height, work.Height - 40));
                Location = new Point(work.Left + (work.Width - Width) / 2, work.Top + (work.Height - Height) / 2); wrap();
                motionClock.Start(); ResumeAnimation();
            };
            start.Click += delegate { Begin(); };
            FormClosing += delegate(object sender, FormClosingEventArgs e) { if (busy) e.Cancel = true; };
            Resize += delegate { if (WindowState == FormWindowState.Minimized) animation.Stop(); else ResumeAnimation(); };
            FormClosed += delegate { animation.Stop(); animation.Dispose(); progressRefresh.Stop(); progressRefresh.Dispose(); };
            CancelButton = cancel; ResumeLayout(true); wrap();
        }
        private static Label TextBlock(string text, Color color, int top, int bottom)
        { return new Label { Text = text, ForeColor = color, AutoSize = true, Dock = DockStyle.Top, Margin = new Padding(0, top, 0, bottom), UseMnemonic = false }; }
        private void ApplyDarkTitleBar()
        {
            SetupTheme.ApplyTitleBar(this);
        }
        private void AnimateFrame()
        {
            // Painting only: the worker thread never waits for a frame.
            if (!Visible || WindowState == FormWindowState.Minimized) { animation.Stop(); return; }
            double elapsed = motionClock.Elapsed.TotalSeconds;
            hero.Phase = progress.Phase = elapsed; hero.Busy = busy; hero.InvalidateMark();
            if (busy || progress.Busy) { progress.Busy = busy; progress.Invalidate(); }
            // Idle: stop once the mark has settled, and in any case a few seconds after work ended.
            if (!busy && ((elapsed > 2.4 && hero.Settled) || elapsed - idleSince > 8)) animation.Stop();
        }
        private void ResumeAnimation()
        {
            if (!SetupTheme.Motion || IsDisposed || !Visible || WindowState == FormWindowState.Minimized) return;
            int interval = busy ? 33 : 16;
            if (animation.Interval != interval) animation.Interval = interval;
            if (!busy) idleSince = motionClock.Elapsed.TotalSeconds;
            animation.Start();
        }
        private void SetRemaining(double share)
        { hero.Progress = share; if (!SetupTheme.Motion) hero.InvalidateMark(); }
        private void Begin()
        {
            if (busy) return;
            if (finished) { Close(); return; }
            busy = true; Failure = null; TestFailureStack = null; start.Enabled = false; cancel.Enabled = false; removeData.Enabled = false; bool deleteData = removeData.Checked;
            ResetProgress(progressRun + 1); progress.Visible = true; ResumeAnimation(); progressRefresh.Start();
            UninstallProgressReporter reporter = new UninstallProgressReporter(QueueProgress, progressRun);
            BackgroundWorker worker = new BackgroundWorker();
            worker.DoWork += delegate(object sender, DoWorkEventArgs e)
            {
                reporter.Phase("verify", SetupText.T("uprog.verifyRegistration"), -1);
                UninstallContext fresh = UninstallRegistration.Verify(context.Root);
                e.Result = UninstallCore.RemoveWithProgress(fresh, deleteData, delegate(UninstallContext item) { UninstallCore.Stop(item, reporter); }, reporter, true);
            };
            worker.RunWorkerCompleted += delegate(object sender, RunWorkerCompletedEventArgs e)
            {
                FlushLatestProgress(); progressRefresh.Stop();
                // The mark slows down and settles; the frame timer then stops itself.
                busy = false; ResumeAnimation(); start.Enabled = true; cancel.Enabled = true;
                if (e.Error != null) { status.Text = e.Error is UninstallPendingException ? SetupText.T("uninstall.pendingStatus") : SetupText.T("uninstall.failedStatus"); start.Text = SetupText.T("uninstall.retry"); removeData.Enabled = true; Failure = e.Error.Message;
                    UninstallPendingException remaining = e.Error as UninstallPendingException;
                    FinishProgress(false, status.Text, remaining == null ? (long?)null : remaining.PendingCount);
                    if (testNoDialog) TestFailureStack = e.Error.StackTrace;
                    if (!testNoDialog) SetupDialog.ShowWarning(this, e.Error.Message, SetupText.T("uninstall.notFinishedTitle")); return; }
                finished = true; status.Text = (string)e.Result; start.Text = SetupText.T("uninstall.close"); start.Danger = false; FinishProgress(true, status.Text);
            };
            worker.RunWorkerAsync();
        }
        internal void ResetProgress(int run)
        {
            lock (progressGate) { progressRun = run; progressFinished = false; latestProgress = null; lastAppliedProgress = null; }
            progress.Value = 0; progress.Style = ProgressBarStyle.Continuous; progressDetails.Text = SetupText.T("uprog.preparing");
            started = true; SetRemaining(1);
        }
        internal void QueueProgress(UninstallProgress value)
        { lock (progressGate) { if (!progressFinished && value.RunId == progressRun) latestProgress = value; } }
        internal void FlushLatestProgress()
        {
            UninstallProgress value;
            lock (progressGate) { value = latestProgress; latestProgress = null; }
            if (value != null) ApplyProgress(value);
            else if (!progressFinished && lastAppliedProgress != null)
            {
                long silent = (long)(1000.0 * (Stopwatch.GetTimestamp() - lastAppliedTicks) / Stopwatch.Frequency);
                // No news for a while: keep the counts, advance the clock and
                // stop promising an estimate until the next report arrives.
                if (silent >= 1500) progressDetails.Text = DescribeProgress(lastAppliedProgress, lastAppliedProgress.ElapsedMilliseconds + silent, true);
            }
        }
        internal void ApplyProgress(UninstallProgress value)
        {
            if (progressFinished || value.RunId != progressRun) return;
            lastAppliedProgress = value; lastAppliedTicks = Stopwatch.GetTimestamp();
            status.Text = value.Message;
            bool fixedTotal = value.Total > 0 && (value.Phase == "check" || value.Phase == "remove" || value.Phase == "finalize" || value.Phase == "complete");
            progress.Style = ProgressBarStyle.Continuous;
            progress.Value = fixedTotal ? value.Percent.Value : 0;
            // Dots go out only while items are really being removed; the checks
            // before that leave the mark whole.
            if (fixedTotal && value.Phase != "check") SetRemaining(Math.Min(hero.Progress, 1 - Math.Min(1.0, (double)value.Completed / value.Total)));
            progressDetails.Text = DescribeProgress(value, value.ElapsedMilliseconds, false);
        }
        // Counts and timing in the learner's language. stale: no report for a
        // while, so the estimate is replaced by a waiting note.
        internal static string DescribeProgress(UninstallProgress value, long elapsedMilliseconds, bool stale)
        {
            bool fixedTotal = value.Total > 0 && (value.Phase == "check" || value.Phase == "remove" || value.Phase == "finalize" || value.Phase == "complete");
            List<string> parts = new List<string>();
            if (fixedTotal)
            {
                string label = SetupText.T(value.Phase == "check" ? "uprog.label.check" : value.Phase == "finalize" ? "uprog.label.finalize" : "uprog.label.other");
                parts.Add(label + " " + value.Percent + "%");
                parts.Add(SetupText.F("uprog.done", value.Completed, value.Total));
            }
            else
            {
                parts.Add(SetupText.T("uprog.counting"));
                if (value.Phase == "discover" || value.Phase == "workspaces") parts.Add(SetupText.F("uprog.found", value.Attempted));
            }
            if (value.Phase == "remove" || value.Phase == "finalize") parts.Add(SetupText.F("uprog.handled", value.Attempted));
            if (value.Pending > 0) parts.Add(SetupText.F("uprog.pending", value.Pending));
            if (value.Retained > 0) parts.Add(SetupText.F("uprog.protected", value.Retained));
            if (value.Phase == "check") parts.Add(SetupText.F("uprog.read", (value.BytesRead / (1024.0 * 1024.0)).ToString("0.0", System.Globalization.CultureInfo.CurrentCulture)));
            string separator = SetupText.T("sep.item");
            List<string> timing = new List<string>();
            timing.Add(SetupText.F("uprog.elapsed", elapsedMilliseconds / 1000));
            if (stale) { timing.Add(SetupText.T("uprog.waiting")); timing.Add(SetupText.T("uprog.etaUnknown")); }
            else timing.Add(value.EtaMinimumSeconds.HasValue
                ? SetupText.F("uprog.eta", value.EtaMinimumSeconds.Value.ToString("0"), value.EtaMaximumSeconds.Value.ToString("0"))
                : SetupText.T("uprog.etaUnknown"));
            return String.Join(separator, parts.ToArray()) + "\r\n" + String.Join(separator, timing.ToArray());
        }
        internal void FinishProgress(bool success, string message)
        { FinishProgress(success, message, null); }
        private void FinishProgress(bool success, string message, long? pendingCount)
        {
            lock (progressGate) { progressFinished = true; latestProgress = null; }
            progress.Style = ProgressBarStyle.Continuous; status.Text = message;
            if (success) { SetRemaining(0); progress.Value = 100; progressDetails.Text = "100%" + SetupText.T("sep.item") + SetupText.T("uprog.complete"); }
            else
            {
                progress.Value = 0; progress.Visible = false;
                List<string> parts = new List<string>();
                parts.Add(SetupText.T("uprog.notFinished"));
                if (lastAppliedProgress != null && (lastAppliedProgress.Phase == "remove" || lastAppliedProgress.Phase == "finalize"))
                    parts.Add(SetupText.F("uprog.done", lastAppliedProgress.Completed, lastAppliedProgress.Total));
                long blocked = pendingCount ?? (lastAppliedProgress == null ? 0 : lastAppliedProgress.Pending);
                if (blocked > 0) parts.Add(SetupText.F("uprog.pending", blocked));
                parts.Add(SetupText.T("uprog.keptForRetry"));
                progressDetails.Text = String.Join(SetupText.T("sep.item"), parts.ToArray());
            }
        }
    }

    internal sealed class UninstallPendingException : IOException
    {
        internal UninstallPendingException(string message) : base(message) { }
        internal int PendingCount;
    }

    // This index caches lexical boundaries only, never filesystem attributes or
    // permission results. Deletion still checks the live ancestor chain.
    internal sealed class UninstallProtectionIndex
    {
        private readonly HashSet<string> exact = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        private readonly List<string> ordered;
        internal UninstallProtectionIndex(IEnumerable<string> folders)
        { foreach (string folder in folders) exact.Add(Path.GetFullPath(folder).TrimEnd('\\')); ordered = new List<string>(exact); ordered.Sort(StringComparer.OrdinalIgnoreCase); }
        internal bool Within(string value)
        {
            string path = Path.GetFullPath(value).TrimEnd('\\');
            while (!String.IsNullOrEmpty(path))
            { if (exact.Contains(path)) return true; path = Path.GetDirectoryName(path); if (path != null) path = path.TrimEnd('\\'); }
            return false;
        }
        internal bool Overlaps(string value)
        {
            if (Within(value)) return true;
            string prefix = Path.GetFullPath(value).TrimEnd('\\') + "\\";
            int index = ordered.BinarySearch(prefix, StringComparer.OrdinalIgnoreCase); if (index < 0) index = ~index;
            return index < ordered.Count && ordered[index].StartsWith(prefix, StringComparison.OrdinalIgnoreCase);
        }
    }
    internal sealed class UninstallRetryQueue
    {
        private sealed class Item { internal string Path; internal Action Action; }
        private readonly List<Item> waiting = new List<Item>();
        private readonly Dictionary<string, string> pending;
        private readonly Func<long> clock;
        private readonly Action<int> sleep;
        internal long WaitedMilliseconds;
        internal int RetryAttempts;
        internal UninstallRetryQueue(Dictionary<string, string> failures) : this(failures, ProductionClock(), Thread.Sleep) { }
        internal UninstallRetryQueue(Dictionary<string, string> failures, Func<long> now, Action<int> delay)
        { pending = failures; clock = now; sleep = delay; }
        private static Func<long> ProductionClock() { Stopwatch watch = Stopwatch.StartNew(); return delegate { return watch.ElapsedMilliseconds; }; }
        internal static bool SharingViolation(IOException error)
        {
            Win32Exception native = error.InnerException as Win32Exception;
            int code = native != null ? native.NativeErrorCode : error.HResult & 0xffff;
            return code == 32 || code == 33;
        }
        internal void Submit(string path, Action action)
        {
            try { UninstallCore.TryItem(path, pending, action, true); }
            catch (IOException) { waiting.Add(new Item { Path = path, Action = action }); }
        }
        internal void Drain(Action<int> report)
        {
            long deadline = clock() + 3000;
            for (int round = 0; waiting.Count > 0 && round < 15 && clock() < deadline; round++)
            {
                if (report != null) report(waiting.Count);
                int delay = (int)Math.Min(200, deadline - clock()); if (delay <= 0) break;
                sleep(delay); WaitedMilliseconds += delay;
                for (int index = waiting.Count - 1; index >= 0 && clock() < deadline; index--)
                {
                    Item item = waiting[index];
                    try { RetryAttempts++; UninstallCore.TryItem(item.Path, pending, item.Action, true); waiting.RemoveAt(index); }
                    catch (IOException) { }
                }
            }
            foreach (Item item in waiting) pending[item.Path] = SetupText.T("uninstall.fileInUse");
            waiting.Clear();
        }
    }

    // The installed launcher may contain a multi-gigabyte embedded payload.
    // Stream its rollback copy to disk instead of allocating a byte[] (2 GiB
    // limit). Keep copies outside the installation being removed, and retain
    // them if a failed rollback needs manual recovery.
    internal sealed class UninstallFinalizationBackup : IDisposable
    {
        private readonly string directory;
        private readonly Dictionary<string, string> files = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        private bool retain;
        internal UninstallFinalizationBackup()
        {
            directory = Path.Combine(Path.GetTempPath(), "DeepSteam-uninstall-rollback-" + Guid.NewGuid().ToString("N"));
            UninstallRegistration.PlainPath(Path.GetDirectoryName(directory));
            if (Directory.Exists(directory) || File.Exists(directory)) throw new IOException("Rollback directory already exists.");
            Directory.CreateDirectory(directory); UninstallRegistration.PlainPath(directory);
        }
        internal void Capture(string path)
        {
            UninstallRegistration.PlainPath(path);
            string backup = Path.Combine(directory, Guid.NewGuid().ToString("N") + ".bak");
            // Register even a partial copy so Dispose cleans up a disk-full failure.
            files.Add(path, backup);
            File.Copy(Package.Extended(path), Package.Extended(backup), false);
        }
        internal void RestoreMissing(Dictionary<string, string> pending)
        {
            foreach (KeyValuePair<string, string> item in files)
                if (!File.Exists(Package.Extended(item.Key)))
                {
                    bool restored = UninstallCore.TryItem(item.Key, pending, delegate {
                        UninstallRegistration.PlainPath(item.Key); UninstallRegistration.PlainPath(item.Value);
                        File.Copy(Package.Extended(item.Value), Package.Extended(item.Key), false);
                    });
                    if (!restored) { retain = true; pending[item.Key] += SetupText.F("uninstall.rollbackBackup", item.Value); }
                }
        }
        public void Dispose()
        {
            if (retain) return;
            foreach (string path in files.Values)
            {
                try { UninstallRegistration.PlainPath(path); File.Delete(Package.Extended(path)); }
                catch (IOException) { } catch (UnauthorizedAccessException) { }
            }
            try { UninstallRegistration.PlainPath(directory); Directory.Delete(directory, false); }
            catch (IOException) { } catch (UnauthorizedAccessException) { }
        }
    }

    internal static class UninstallCore
    {
        private static bool AddLegacyFactoryFiles(UninstallContext context)
        {
            // Earlier registrations excluded these factory files as generic
            // user settings/reports. Only the payload manifest already anchored
            // in this installation's trusted inventory may restore ownership.
            UninstallFile inventory = context.Files.Find(delegate(UninstallFile row) { return row.Path == "installer/payload-manifest.json"; });
            if (inventory == null) return false;
            string path = UninstallRegistration.Child(context.Root, inventory.Path);
            UninstallRegistration.PlainPath(path);
            if (!File.Exists(path) || new FileInfo(path).Length != inventory.Bytes || UninstallRegistration.Sha(path) != inventory.Hash) return false;
            Dictionary<string, object> manifest = (Dictionary<string, object>)UninstallRegistration.Json(path);
            bool changed = false;
            foreach (object raw in (object[])manifest["files"])
            {
                Dictionary<string, object> row = (Dictionary<string, object>)raw;
                string name = (string)row["path"];
                string normalized = name.Replace('\\', '/').ToLowerInvariant();
                if (normalized != "runtime/python/lib/site-packages/pageindex/config.yaml" &&
                    normalized != "reports/demo-lesson-video.mp4" && normalized != "reports/usability-repair-manifest.json") continue;
                if (context.Files.Exists(delegate(UninstallFile item) { return String.Equals(item.Path, name, StringComparison.OrdinalIgnoreCase); })) continue;
                UninstallRegistration.Child(context.Root, name);
                string hash = (string)row["sha256"]; long bytes = Convert.ToInt64(row["bytes"]);
                if (!Regex.IsMatch(hash, "^[a-f0-9]{64}$") || bytes < 0) throw new IOException("Factory ownership inventory is invalid.");
                context.Files.Add(new UninstallFile { Path = name, Hash = hash, Bytes = bytes }); changed = true;
            }
            return changed;
        }
        internal static bool OverlapsProtected(string path, List<string> protectedFolders)
        {
            foreach (string folder in protectedFolders)
                if (UninstallRegistration.Under(path, folder) || UninstallRegistration.Under(folder, path)) return true;
            return false;
        }
        internal static List<string> WorkspaceFolders(UninstallContext context)
        { return WorkspaceFolders(context, null); }
        private static List<string> WorkspaceFolders(UninstallContext context, UninstallProgressReporter progress)
        {
            List<string> result = new List<string>(context.WorkspaceSnapshot);
            long discovered = 0;
            foreach (string dataRoot in context.DataRoots)
            {
                // These are fixed application-owned summaries, never an arbitrary
                // supplied path. Invalid summaries fail closed before deletion.
                foreach (string relative in new string[] { "runtime/harness-state/profile/workspace-folders.json", "runtime/harness-state/workspace-folders.json" })
                {
                    string file = UninstallRegistration.Child(dataRoot, relative);
                    // File.Exists hides access errors as false. An unreadable
                    // workspace registration cannot authorize any deletion.
                    if (!Exists(file)) continue;
                    UninstallRegistration.PlainPath(file);
                    if (new FileInfo(file).Length > 4 * 1024 * 1024) throw new IOException(SetupText.T("err.workspaceRegistryTooLarge"));
                    Dictionary<string, object> value = (Dictionary<string, object>)UninstallRegistration.Json(file);
                    if (Convert.ToInt32(value["schema"]) != 1) throw new IOException(SetupText.T("err.workspaceRegistryUnknown"));
                    foreach (object raw in (object[])value["folders"])
                    {
                        string folder = raw as string;
                        if (String.IsNullOrEmpty(folder) || !Path.IsPathRooted(folder)) throw new IOException(SetupText.T("err.workspaceLocationInvalid"));
                        result.Add(Path.GetFullPath(folder).TrimEnd('\\'));
                    }
                }
                foreach (string relative in new string[] { "data/deeptutor", "data/materials", "data/uploads",
                    "runtime/harness-state/profile/attachments", "runtime/harness-state/attachments", "runtime/deeptutor-home/data" })
                    result.Add(UninstallRegistration.Child(dataRoot, relative));
                List<string> nativeCatalogs = new List<string>();
                // Native catalogs were fully read before the first deletion.
                // The hash-anchored snapshot survives a missing Python runtime
                // and can only retain additional locations, never own files.
                if (!context.WorkspaceSnapshotReady || Exists(Path.Combine(context.Root, "runtime", "python", "python.exe")))
                    FindNativeCatalogs(UninstallRegistration.Child(dataRoot, "runtime/deeptutor-home"), nativeCatalogs,
                        delegate { discovered++; if (progress != null) progress.Discovered(discovered); });
                foreach (string catalog in nativeCatalogs)
                {
                    if (progress != null) progress.Waiting(SetupText.T("uprog.readingWorkspaces"));
                    result.AddRange(ReadNativeCatalog(context, catalog, progress));
                }
            }
            return new List<string>(new HashSet<string>(result, StringComparer.OrdinalIgnoreCase));
        }
        internal static void FindNativeCatalogs(string folder, List<string> files)
        { FindNativeCatalogs(folder, files, null); }
        private static void FindNativeCatalogs(string folder, List<string> files, Action found)
        {
            if (!Exists(folder)) return;
            UninstallRegistration.PlainPath(folder);
            foreach (string entry in Directory.EnumerateFileSystemEntries(Package.Extended(folder)))
            {
                if (found != null) found();
                string path = entry.StartsWith(@"\\?\") ? entry.Substring(4) : entry;
                // A linked catalog could hide registered workspaces. Fail closed
                // rather than treating an unreadable native catalog as empty.
                FileAttributes attributes = File.GetAttributes(entry);
                if ((attributes & FileAttributes.ReparsePoint) != 0)
                    throw new IOException(SetupText.T("err.legacyWorkspaceLinks"));
                if ((attributes & FileAttributes.Directory) != 0) FindNativeCatalogs(path, files, found);
                else if (String.Equals(Path.GetFileName(path), "workspaces.sqlite3", StringComparison.OrdinalIgnoreCase)) files.Add(path);
            }
        }
        internal static List<string> ReadNativeCatalog(UninstallContext context, string catalog)
        { return ReadNativeCatalog(context, catalog, null); }
        private static List<string> ReadNativeCatalog(UninstallContext context, string catalog, UninstallProgressReporter progress)
        {
            string python = Path.Combine(context.Root, "runtime", "python", "python.exe");
            UninstallFile row = context.Files.Find(delegate(UninstallFile file) { return file.Path == "runtime/python/python.exe"; });
            if (row == null || !File.Exists(python) || UninstallRegistration.Sha(python) != row.Hash)
                throw new IOException(SetupText.T("err.noTrustedReader"));
            UninstallRegistration.PlainPath(catalog);
            string code = "import base64,json,sqlite3,sys; from pathlib import Path; " +
                "db=sqlite3.connect(Path(sys.argv[1]).as_uri()+'?mode=ro',uri=True); " +
                "rows=db.execute('SELECT payload FROM workspaces').fetchall(); " +
                "paths=[json.loads(raw[0]).get('path') for raw in rows]; " +
                "tables={r[0] for r in db.execute(\"SELECT name FROM sqlite_master WHERE type='table'\")}; " +
                "meta=db.execute(\"SELECT value FROM metadata WHERE key='root'\").fetchall() if 'metadata' in tables else []; " +
                "paths += [json.loads(r[0]) for r in meta]; db.close(); " +
                "[print(base64.b64encode(p.encode('utf-8')).decode('ascii')) for p in paths if isinstance(p,str) and p]";
            List<string> output = new List<string>(); int characters = 0;
            ProcessStartInfo info = new ProcessStartInfo { FileName = python,
                Arguments = "-I -B -c " + InstallerForm.Quote(code) + " " + InstallerForm.Quote(catalog),
                WorkingDirectory = context.Root, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardOutput = true, RedirectStandardError = true };
            using (Process helper = new Process())
            {
                helper.StartInfo = info;
                helper.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e) {
                    if (e.Data != null) lock (output) { characters += e.Data.Length; if (characters < 4 * 1024 * 1024) output.Add(e.Data); }
                };
                helper.ErrorDataReceived += delegate { };
                helper.Start(); helper.BeginOutputReadLine(); helper.BeginErrorReadLine();
                if (!WaitForExit(helper, 30000, progress, SetupText.T("uprog.readingWorkspacesNoDelete"))) { helper.Kill(); throw new IOException(SetupText.T("err.workspaceReadTimeout")); }
                helper.WaitForExit();
                if (helper.ExitCode != 0 || characters >= 4 * 1024 * 1024) throw new IOException(SetupText.T("err.workspaceReadIncomplete"));
            }
            List<string> result = new List<string>();
            foreach (string encoded in output)
            {
                string path = UninstallRegistration.UnB64(encoded);
                if (!Path.IsPathRooted(path)) throw new IOException(SetupText.T("err.workspacePathInvalid"));
                result.Add(Path.GetFullPath(path).TrimEnd('\\'));
            }
            return result;
        }
        internal static void Stop(UninstallContext context)
        { Stop(context, null); }
        internal static void Stop(UninstallContext context, UninstallProgressReporter progress)
        {
            CloseInstalledLaunchers(context, progress);
            string desktop = Path.Combine(context.Root, "runtime", "desktop", "DeepSteam Desktop.exe");
            bool quitRequested = false;
            foreach (Process process in Process.GetProcesses())
            {
                try
                {
                    if (!String.Equals(process.MainModule.FileName, desktop, StringComparison.OrdinalIgnoreCase)) continue;
                    DateTime created = process.StartTime;
                    if (process.StartTime != created || !String.Equals(process.MainModule.FileName, desktop, StringComparison.OrdinalIgnoreCase)) continue;
                    if (!quitRequested && SupportsGracefulQuit(context))
                    {
                        UninstallFile desktopRow = context.Files.Find(delegate(UninstallFile file) { return file.Path == "runtime/desktop/DeepSteam Desktop.exe"; });
                        UninstallRegistration.PlainPath(desktop);
                        if (desktopRow == null || new FileInfo(desktop).Length != desktopRow.Bytes || UninstallRegistration.Sha(desktop) != desktopRow.Hash)
                            throw new IOException(SetupText.T("err.desktopModified"));
                        using (Process request = Process.Start(new ProcessStartInfo { FileName = desktop,
                            Arguments = "--quit --install-root=" + InstallerForm.Quote(context.Root), WorkingDirectory = context.Root,
                            UseShellExecute = false, CreateNoWindow = true })) { }
                        quitRequested = true;
                    }
                    if (quitRequested && WaitForExit(process, 2000, progress, SetupText.T("uprog.askingQuit"))) continue;
                    if (process.StartTime != created || !String.Equals(process.MainModule.FileName, desktop, StringComparison.OrdinalIgnoreCase))
                        throw new IOException(SetupText.T("err.desktopIdentityChanged"));
                    // Old versions do not handle --quit. Keep their graceful
                    // window-close fallback; never kill a busy or hidden process.
                    if (process.MainWindowHandle != IntPtr.Zero) process.CloseMainWindow();
                    if (!WaitForExit(process, quitRequested ? 88000 : 90000, progress, SetupText.T("uprog.waitingSave"))) throw new IOException(SetupText.T("err.desktopClosing"));
                }
                catch (Win32Exception) { }
                catch (InvalidOperationException) { }
                finally { process.Dispose(); }
            }
            string script = Path.Combine(context.Root, "installer", "Stop-DeepSteam.ps1");
            UninstallFile record = context.Files.Find(delegate(UninstallFile row) { return row.Path == "installer/Stop-DeepSteam.ps1"; });
            if (record != null && File.Exists(script))
            {
                UninstallRegistration.PlainPath(script);
                if (!File.Exists(script) || UninstallRegistration.Sha(script) != record.Hash) throw new IOException(SetupText.T("err.stopScriptModified"));
                ProcessStartInfo info = new ProcessStartInfo { FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "WindowsPowerShell", "v1.0", "powershell.exe"),
                    Arguments = "-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File " + InstallerForm.Quote(script) + " -InstallRoot " + InstallerForm.Quote(context.Root),
                    WorkingDirectory = context.Root, UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true };
                using (Process helper = new Process())
                {
                    helper.StartInfo = info; helper.OutputDataReceived += delegate { }; helper.ErrorDataReceived += delegate { };
                    helper.Start(); helper.BeginOutputReadLine(); helper.BeginErrorReadLine();
                    if (!WaitForExit(helper, 180000, progress, SetupText.T("uprog.stoppingServicesNoDelete"))) throw new IOException(SetupText.T("err.servicesStillExiting"));
                    if (helper.ExitCode != 0) throw new IOException(SetupText.T("err.servicesNotStopped"));
                }
            }
            foreach (Process process in Process.GetProcesses())
            {
                try
                {
                    if (process.Id != Process.GetCurrentProcess().Id && UninstallRegistration.Under(process.MainModule.FileName, context.Root))
                        throw new IOException(SetupText.T("err.programsStillRunning"));
                }
                catch (Win32Exception) { }
                catch (InvalidOperationException) { }
                finally { process.Dispose(); }
            }
        }
        internal static bool SupportsGracefulQuit(UninstallContext context)
        {
            foreach (string name in new string[] { "desktop/package.json", "runtime/desktop/resources/app/package.json" })
            {
                UninstallFile row = context.Files.Find(delegate(UninstallFile file) { return file.Path == name; });
                if (row == null) continue;
                string path = UninstallRegistration.Child(context.Root, name); if (!Exists(path)) continue;
                UninstallRegistration.PlainPath(path);
                if (row.Bytes > 64 * 1024 || new FileInfo(path).Length != row.Bytes || UninstallRegistration.Sha(path) != row.Hash)
                    throw new IOException(SetupText.T("err.quitRecordModified"));
                Dictionary<string, object> value = UninstallRegistration.Json(path) as Dictionary<string, object>; object protocol;
                if (value != null && value.TryGetValue("deepsteamGracefulQuitProtocol", out protocol) && protocol is int && (int)protocol == 1) return true;
            }
            return false;
        }
        internal static bool IsServiceLauncherCommand(string command, string executable)
        {
            int count;
            IntPtr values = CommandLineToArgvW(command ?? "", out count);
            if (values == IntPtr.Zero) return false;
            try
            {
                if (count < 1 || count > 2) return false;
                string first = Marshal.PtrToStringUni(Marshal.ReadIntPtr(values));
                if (!Path.IsPathRooted(first) || !String.Equals(Path.GetFullPath(first), executable, StringComparison.OrdinalIgnoreCase)) return false;
                if (count == 1) return true;
                string argument = Marshal.PtrToStringUni(Marshal.ReadIntPtr(values, IntPtr.Size));
                return argument == "--launch" || argument == "--stop";
            }
            finally { LocalFree(values); }
        }
        private static string LauncherCommand(Process process)
        {
            int required;
            NtQueryInformationProcess(process.Handle, 60, IntPtr.Zero, 0, out required);
            if (required < 16 || required > 128 * 1024) throw new IOException(SetupText.T("err.launcherUnverifiable"));
            IntPtr buffer = Marshal.AllocHGlobal(required);
            try
            {
                if (NtQueryInformationProcess(process.Handle, 60, buffer, required, out required) != 0)
                    throw new IOException(SetupText.T("err.launcherUnverifiable"));
                int length = (ushort)Marshal.ReadInt16(buffer);
                IntPtr text = Marshal.ReadIntPtr(buffer, IntPtr.Size == 8 ? 8 : 4);
                long offset = text.ToInt64() - buffer.ToInt64();
                if (length % 2 != 0 || offset < 0 || offset + length > required) throw new IOException(SetupText.T("err.launcherArgsIncomplete"));
                return Marshal.PtrToStringUni(text, length / 2);
            }
            finally { Marshal.FreeHGlobal(buffer); }
        }
        internal static void CloseInstalledLaunchers(UninstallContext context)
        { CloseInstalledLaunchers(context, null); }
        private static void CloseInstalledLaunchers(UninstallContext context, UninstallProgressReporter progress)
        {
            string expected = Path.Combine(context.Root, "DeepSteam.exe");
            UninstallFile row = context.Files.Find(delegate(UninstallFile file) { return file.Path == "DeepSteam.exe"; });
            foreach (Process process in Process.GetProcesses())
            {
                try
                {
                    if (process.Id == Process.GetCurrentProcess().Id || !String.Equals(process.MainModule.FileName, expected, StringComparison.OrdinalIgnoreCase)) continue;
                    DateTime created = process.StartTime;
                    if (row == null || !File.Exists(expected) || new FileInfo(expected).Length != row.Bytes || UninstallRegistration.Sha(expected) != row.Hash ||
                        !IsServiceLauncherCommand(LauncherCommand(process), expected))
                        throw new IOException(SetupText.T("err.launcherRunning"));
                    if (process.StartTime != created || !String.Equals(process.MainModule.FileName, expected, StringComparison.OrdinalIgnoreCase))
                        throw new IOException(SetupText.T("err.launcherIdentityChanged"));
                    // Graceful close only: the launcher's busy handler refuses
                    // to close during startup/installation. Never force-kill it.
                    if (process.MainWindowHandle == IntPtr.Zero || !process.CloseMainWindow() || !WaitForExit(process, 10000, progress, SetupText.T("uprog.waitingLauncher")))
                        throw new IOException(SetupText.T("err.launcherBusy"));
                }
                catch (Win32Exception) { }
                catch (InvalidOperationException) { }
                finally { process.Dispose(); }
            }
        }
        private static bool WaitForExit(Process process, int timeout, UninstallProgressReporter progress, string message)
        {
            Stopwatch watch = Stopwatch.StartNew();
            do
            {
                if (process.WaitForExit((int)Math.Min(500, Math.Max(0, timeout - watch.ElapsedMilliseconds)))) return true;
                if (progress != null) progress.Waiting(message);
            } while (watch.ElapsedMilliseconds < timeout);
            return process.HasExited;
        }
        [DllImport("ntdll.dll")]
        private static extern int NtQueryInformationProcess(IntPtr process, int informationClass, IntPtr information, int length, out int returned);
        [DllImport("shell32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr CommandLineToArgvW(string commandLine, out int count);
        [DllImport("kernel32.dll")]
        private static extern IntPtr LocalFree(IntPtr pointer);
        internal static string Remove(UninstallContext context, bool deleteData, Action<UninstallContext> stop, Action<string> progress, bool registration)
        {
            string last = null;
            return RemoveWithProgress(context, deleteData, stop, new UninstallProgressReporter(delegate(UninstallProgress value) {
                if (value.Message != last) { last = value.Message; progress(value.Message); }
            }, 0), registration);
        }
        internal static string RemoveWithProgress(UninstallContext context, bool deleteData, Action<UninstallContext> stop, UninstallProgressReporter progress, bool registration)
        {
            UninstallRegistration.Root(context.Root);
            progress.Phase("stop", SetupText.T("uprog.stoppingServices"), -1); stop(context);
            progress.Phase("workspaces", SetupText.T("uprog.checkingWorkspaces"), -1);
            bool legacyOwnershipChanged = AddLegacyFactoryFiles(context);
            List<string> protectedFolders = WorkspaceFolders(context, progress);
            UninstallProtectionIndex protection = new UninstallProtectionIndex(protectedFolders);
            List<string> files = new List<string>(); List<string> retained = new List<string>();
            Dictionary<string, string> pending = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            UninstallRetryQueue retry = new UninstallRetryQueue(pending);
            HashSet<string> directories = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            progress.Phase("check", SetupText.T("uprog.checkingManifest"), context.Files.Count);
            long checkedFiles = 0;
            foreach (UninstallFile row in context.Files)
            {
                UninstallFile candidate = row;
                string path = UninstallRegistration.Child(context.Root, row.Path);
                retry.Submit(path, delegate {
                    if (!Exists(path)) return;
                    UninstallRegistration.PlainPath(path);
                    if (protection.Overlaps(path) || new FileInfo(Package.Extended(path)).Length != candidate.Bytes || UninstallRegistration.Sha(path, progress.ReadBytes) != candidate.Hash)
                    { retained.Add(candidate.Path); return; }
                    CheckUnlocked(path);
                    files.Add(path); string folder = Path.GetDirectoryName(path);
                    while (!String.Equals(folder, context.Root, StringComparison.OrdinalIgnoreCase)) { directories.Add(folder); folder = Path.GetDirectoryName(folder); }
                });
                checkedFiles++; progress.Counts(checkedFiles, checkedFiles, pending.Count, retained.Count);
            }
            progress.Emit(true);
            List<string> dataFiles = new List<string>(); List<string> dataFolders = new List<string>();
            if (deleteData)
            {
                progress.Phase("discover", SetupText.T("uprog.countingData"), -1);
                long discovered = 0;
                foreach (string dataRoot in context.DataRoots)
                {
                    if (!String.Equals(dataRoot, context.Root, StringComparison.OrdinalIgnoreCase))
                    {
                        string owner = Path.Combine(dataRoot, ".deepsteam-data-owner"); UninstallRegistration.PlainPath(owner);
                        if (!File.Exists(owner) || File.ReadAllText(owner).Trim() != context.Id)
                            throw new IOException(SetupText.T("err.dataNotBound"));
                    }
                    foreach (string relative in new string[] { "data/learning.sqlite3", "data/learning.sqlite3-wal", "data/learning.sqlite3-shm", "deepsteam-storage.json" })
                    {
                        string file = UninstallRegistration.Child(dataRoot, relative);
                        if (!protection.Overlaps(file))
                            TryItem(file, pending, delegate { if (Exists(file)) dataFiles.Add(file); });
                    }
                    foreach (string relative in new string[] { "cache", "logs", "runtime/temp", "runtime/deeptutor-home", "runtime/harness-state", "runtime/openmaic-standalone/data", "data/openmaic" })
                        CollectData(UninstallRegistration.Child(dataRoot, relative), protection, dataFiles, dataFolders, pending,
                            delegate { discovered++; progress.Discovered(discovered); });
                }
                List<string> candidates = new List<string>(new HashSet<string>(dataFiles, StringComparer.OrdinalIgnoreCase)); dataFiles.Clear();
                foreach (string candidate in candidates)
                {
                    string path = candidate;
                    retry.Submit(path, delegate { UninstallRegistration.PlainPath(path); CheckUnlocked(path); dataFiles.Add(path); });
                }
            }
            progress.Phase("locks", SetupText.T("uprog.finalChecks"), -1);
            retry.Drain(delegate(int count) { progress.Waiting(SetupText.F("uprog.waitingLocksKept", count)); });
            // Validate every junction before deleting files. Declared links are
            // removed as links only; their targets are never traversed.
            List<string> links = new List<string>();
            foreach (UninstallLink row in context.Links)
            {
                string path = UninstallRegistration.Child(context.Root, row.Path);
                if (protection.Overlaps(path)) { retained.Add(row.Path); continue; }
                bool nested = false;
                foreach (UninstallLink parent in context.Links)
                    if (parent.Path != row.Path && UninstallRegistration.Under(path, UninstallRegistration.Child(context.Root, parent.Path))) { nested = true; break; }
                if (nested) continue;
                TryItem(path, pending, delegate {
                    if (!Exists(path)) return;
                    UninstallRegistration.PlainPath(Path.GetDirectoryName(path));
                    if ((File.GetAttributes(Package.Extended(path)) & FileAttributes.ReparsePoint) == 0) { retained.Add(row.Path); return; }
                    string target = FinalPath(path), expected = UninstallRegistration.Child(context.Root, row.Target);
                    if (!String.Equals(target, expected, StringComparison.OrdinalIgnoreCase)) { retained.Add(row.Path); return; }
                    links.Add(path); directories.Add(Path.GetDirectoryName(path));
                });
            }
            bool snapshotChanged = !context.WorkspaceSnapshotReady || legacyOwnershipChanged;
            foreach (string folder in protectedFolders)
                if (!context.WorkspaceSnapshot.Exists(delegate(string saved) { return String.Equals(saved, folder, StringComparison.OrdinalIgnoreCase); }))
                { context.WorkspaceSnapshot.Add(folder); snapshotChanged = true; }
            if (snapshotChanged)
            {
                context.WorkspaceSnapshotReady = true;
                CommitWorkspaceSnapshot(context);
            }
            // Keep the installed marker and both entry points until every other
            // removal succeeds. A mid-way failure remains launchable for retry.
            List<string> finalFiles = new List<string>();
            files.RemoveAll(delegate(string path) {
                string name = Path.GetFileName(path);
                if (name == Program.InstalledMarker || name == "DeepSteam.exe" || name == "Uninstall-DeepSteam.exe") { finalFiles.Add(path); return true; }
                return false;
            });
            finalFiles.Sort(delegate(string left, string right) {
                return Path.GetFileName(left) == "Uninstall-DeepSteam.exe" ? 1 : Path.GetFileName(right) == "Uninstall-DeepSteam.exe" ? -1 : 0;
            });
            directories.UnionWith(dataFolders);
            List<string> ordered = new List<string>(directories); ordered.Sort(delegate(string left, string right) { return right.Length.CompareTo(left.Length); });
            // The denominator includes unresolved preflight items and one atomic
            // finalization unit. A failed or rolled-back uninstall cannot hit 100%.
            long completed = 0, attempted = pending.Count;
            progress.Phase("remove", SetupText.T("uprog.removing"), (long)links.Count + files.Count + dataFiles.Count + ordered.Count + pending.Count + 1);
            progress.Counts(completed, attempted, pending.Count, retained.Count);
            UninstallRetryQueue removals = new UninstallRetryQueue(pending);
            Action<string, Action> remove = delegate(string path, Action action) {
                attempted++;
                removals.Submit(path, delegate {
                    try { action(); } catch (FileNotFoundException) { } catch (DirectoryNotFoundException) { }
                    completed++; progress.Counts(completed, attempted, pending.Count, retained.Count);
                });
                progress.Counts(completed, attempted, pending.Count, retained.Count);
            };
            foreach (string candidate in links) { string path = candidate; remove(path, delegate { UninstallRegistration.PlainPath(Path.GetDirectoryName(path)); Directory.Delete(Package.Extended(path), false); }); }
            foreach (string candidate in files) { string path = candidate; remove(path, delegate { UninstallRegistration.PlainPath(path); File.Delete(Package.Extended(path)); }); }
            foreach (string candidate in dataFiles) { string path = candidate; remove(path, delegate { UninstallRegistration.PlainPath(path); File.Delete(Package.Extended(path)); }); }
            removals.Drain(delegate(int count) { progress.Waiting(SetupText.F("uprog.waitingLocksHandled", count)); });
            progress.Counts(completed, attempted, pending.Count, retained.Count);
            progress.Waiting(SetupText.T("uprog.cleaningFolders"));
            foreach (string folder in ordered)
            {
                attempted++; if (TryItem(folder, pending, delegate { TryEmpty(folder); })) completed++;
                progress.Counts(completed, attempted, pending.Count, retained.Count);
            }
            progress.Emit(true);
            if (pending.Count > 0) throw Pending(context, pending);
            progress.Finalizing(); attempted++; progress.Counts(completed, attempted, pending.Count, retained.Count);
            // A previous retry report is our diagnostic, never a user input.
            string oldReport = UninstallRegistration.Child(context.Root, "installer/deepsteam-uninstall-retained.txt");
            TryItem(oldReport, pending, delegate { UninstallRegistration.PlainPath(oldReport); File.Delete(Package.Extended(oldReport)); });
            if (deleteData)
                foreach (string folder in context.DataRoots)
                    if (!String.Equals(folder, context.Root, StringComparison.OrdinalIgnoreCase))
                    {
                        string owner = Path.Combine(folder, ".deepsteam-data-owner");
                        TryItem(owner, pending, delegate { UninstallRegistration.PlainPath(owner); if (Exists(owner) && File.ReadAllText(owner).Trim() == context.Id) CheckUnlocked(owner); });
                    }
            foreach (string name in new string[] { UninstallRegistration.ManifestName, UninstallRegistration.IdName })
            {
                string file = Path.Combine(context.Root, name);
                TryItem(file, pending, delegate { UninstallRegistration.PlainPath(file); CheckUnlocked(file); });
            }
            if (pending.Count > 0) throw Pending(context, pending);
            // Final entry points can embed the full installer. Use bounded-
            // memory rollback copies until all final deletes succeed.
            using (UninstallFinalizationBackup finalBackup = new UninstallFinalizationBackup())
            {
            if (deleteData)
                foreach (string folder in context.DataRoots)
                    if (!String.Equals(folder, context.Root, StringComparison.OrdinalIgnoreCase))
                    {
                        string owner = Path.Combine(folder, ".deepsteam-data-owner");
                        TryItem(owner, pending, delegate { if (Exists(owner)) finalBackup.Capture(owner); });
                    }
            foreach (string path in finalFiles)
                TryItem(path, pending, delegate { UninstallRegistration.PlainPath(path); CheckUnlocked(path); finalBackup.Capture(path); });
            if (pending.Count > 0) throw Pending(context, pending);
            foreach (string path in finalFiles) TryItem(path, pending, delegate { UninstallRegistration.PlainPath(path); File.Delete(Package.Extended(path)); });
            if (pending.Count > 0)
            {
                finalBackup.RestoreMissing(pending);
                throw Pending(context, pending);
            }
            string finalizingPath = context.Root;
            try
            {
                // Ownership markers are kept until all selected removals finish.
                if (deleteData)
                    foreach (string folder in context.DataRoots)
                        if (!String.Equals(folder, context.Root, StringComparison.OrdinalIgnoreCase))
                        {
                            string owner = Path.Combine(folder, ".deepsteam-data-owner"); finalizingPath = owner; UninstallRegistration.PlainPath(owner);
                            if (File.Exists(owner) && File.ReadAllText(owner).Trim() == context.Id) File.Delete(owner);
                        }
                finalizingPath = context.Root;
                if (registration) RemoveShortcuts(context);
                finalizingPath = Path.Combine(context.Root, UninstallRegistration.ManifestName); File.Delete(finalizingPath);
                finalizingPath = Path.Combine(context.Root, UninstallRegistration.IdName); File.Delete(finalizingPath);
                finalizingPath = context.Root;
                if (registration) Registry.CurrentUser.DeleteSubKeyTree(UninstallRegistration.RegistryName(context.Id), false);
            }
            catch (Exception)
            {
                finalBackup.RestoreMissing(pending);
                UninstallRegistration.Write(context);
                pending[finalizingPath] = SetupText.T("uninstall.finalizePending");
                throw Pending(context, pending);
            }
            }
            TryEmpty(Path.Combine(context.Root, "installer"));
            TryEmpty(context.Root);
            progress.Complete();
            string gap = SetupText.T("sep.sentence");
            return SetupText.T("uninstall.done") + gap + SetupText.T(deleteData ? "uninstall.doneDataRemoved" : "uninstall.doneDataKept") +
                (retained.Count > 0 ? gap + SetupText.F("uninstall.doneRetained", retained.Count) : "");
        }
        private static void CommitWorkspaceSnapshot(UninstallContext context)
        {
            // Atomically replace only the manifest, then update its existing
            // trust anchor. Keep a same-directory rollback until both succeed;
            // do not rewrite the installation ID or other registration fields.
            string original = File.ReadAllText(context.Manifest, Encoding.UTF8), originalHash = UninstallRegistration.Sha(context.Manifest);
            StringBuilder content = new StringBuilder(original);
            if (!original.EndsWith("\n", StringComparison.Ordinal)) content.Append('\n');
            bool hadSnapshot = false; HashSet<string> savedRows = new HashSet<string>(StringComparer.Ordinal);
            foreach (string line in original.Split('\n'))
            { if (line == "S\tworkspaces-v1") hadSnapshot = true; else if (line.StartsWith("W\t", StringComparison.Ordinal)) savedRows.Add(line); }
            if (!hadSnapshot) content.Append("S\tworkspaces-v1\n");
            foreach (string folder in context.WorkspaceSnapshot)
            {
                string row = "W\t" + UninstallRegistration.B64(folder);
                if (savedRows.Add(row)) content.Append(row).Append('\n');
            }
            string temporary = context.Manifest + ".snapshot-" + Guid.NewGuid().ToString("N"), backup = temporary + ".previous";
            bool replaced = false, keepBackup = false;
            try
            {
                UninstallRegistration.PlainPath(temporary); UninstallRegistration.PlainPath(backup);
                File.WriteAllText(temporary, content.ToString(), new UTF8Encoding(false));
                string hash = UninstallRegistration.Sha(temporary);
                File.Replace(temporary, context.Manifest, backup); replaced = true;
                using (RegistryKey key = Registry.CurrentUser.OpenSubKey(UninstallRegistration.RegistryName(context.Id), true))
                { if (key == null) throw new IOException(SetupText.T("err.registryNotWritable")); key.SetValue("ManifestSha256", hash); }
            }
            catch
            {
                if (replaced)
                {
                    try
                    {
                        File.Replace(backup, context.Manifest, null);
                        string currentHash;
                        using (RegistryKey key = Registry.CurrentUser.OpenSubKey(UninstallRegistration.RegistryName(context.Id)))
                            currentHash = key == null ? originalHash : key.GetValue("ManifestSha256") as string;
                        if (!String.Equals(currentHash, originalHash, StringComparison.Ordinal))
                            using (RegistryKey key = Registry.CurrentUser.OpenSubKey(UninstallRegistration.RegistryName(context.Id), true))
                                if (key != null) key.SetValue("ManifestSha256", originalHash);
                    }
                    catch { keepBackup = true; throw new IOException(SetupText.F("err.snapshotFailed", backup)); }
                }
                context.WorkspaceSnapshotReady = false; context.WorkspaceSnapshot.Clear(); throw;
            }
            finally
            {
                foreach (string file in new string[] { temporary, backup })
                    if (!keepBackup || file != backup)
                        try { UninstallRegistration.PlainPath(file); File.Delete(file); } catch (IOException) { } catch (UnauthorizedAccessException) { }
            }
        }
        internal static void CollectData(string folder, List<string> protectedFolders, List<string> files, List<string> directories)
        { CollectData(folder, new UninstallProtectionIndex(protectedFolders), files, directories, new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase), null); }
        private static void CollectData(string folder, UninstallProtectionIndex protection, List<string> files, List<string> directories, Dictionary<string, string> pending, Action found)
        {
            if (protection.Within(folder)) return;
            TryItem(folder, pending, delegate {
                if (!Exists(folder)) return;
                UninstallRegistration.PlainPath(folder);
                foreach (string entry in Directory.EnumerateFileSystemEntries(Package.Extended(folder)))
                {
                    if (found != null) found();
                    string path = entry.StartsWith(@"\\?\") ? entry.Substring(4) : entry;
                    if (protection.Within(path)) continue;
                    TryItem(path, pending, delegate {
                        FileAttributes attributes = File.GetAttributes(entry);
                        if ((attributes & FileAttributes.ReparsePoint) != 0) return;
                        if ((attributes & FileAttributes.Directory) != 0) CollectData(path, protection, files, directories, pending, found); else files.Add(path);
                    });
                }
                directories.Add(folder);
            });
        }
        private static bool WithinProtected(string path, List<string> protectedFolders)
        {
            foreach (string folder in protectedFolders) if (UninstallRegistration.Under(path, folder)) return true;
            return false;
        }
        private static bool Exists(string path)
        {
            try { File.GetAttributes(Package.Extended(path)); return true; }
            catch (FileNotFoundException) { return false; }
            catch (DirectoryNotFoundException) { return false; }
        }
        internal static bool TryItem(string path, Dictionary<string, string> pending, Action action)
        { return TryItem(path, pending, action, false); }
        internal static bool TryItem(string path, Dictionary<string, string> pending, Action action, bool retrySharing)
        {
            try { action(); return true; }
            catch (FileNotFoundException) { return true; }
            catch (DirectoryNotFoundException) { return true; }
            catch (UnauthorizedAccessException) { pending[path] = "Access denied; preserved"; return false; }
            catch (IOException error) { if (retrySharing && UninstallRetryQueue.SharingViolation(error)) throw; pending[path] = "File in use, unsafe path, or temporarily inaccessible; preserved"; return false; }
            catch (System.Security.SecurityException) { pending[path] = "The current user lacks access; preserved"; return false; }
        }
        private static UninstallPendingException Pending(UninstallContext context, Dictionary<string, string> pending)
        {
            StringBuilder all = new StringBuilder("Removable items were processed. The following items remain. The uninstall entry and registration were preserved; close programs using the files and retry.\r\n");
            List<string> paths = new List<string>(pending.Keys); paths.Sort(StringComparer.OrdinalIgnoreCase);
            foreach (string path in paths) all.Append(path).Append(" — ").Append(pending[path]).Append("\r\n");
            string report = UninstallRegistration.Child(context.Root, "installer/deepsteam-uninstall-retained.txt");
            bool saved = false;
            try { UninstallRegistration.PlainPath(report); Directory.CreateDirectory(Path.GetDirectoryName(report)); File.WriteAllText(Package.Extended(report), all.ToString(), new UTF8Encoding(false)); saved = true; }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            catch (System.Security.SecurityException) { }
            StringBuilder visible = new StringBuilder("Removable items were processed. There are " + pending.Count + " pending items. The uninstall entry and registration were preserved.\r\nClose programs using the files, then click Retry uninstall. Imported attachments and workspaces remain preserved.\r\n\r\n");
            for (int index = 0; index < Math.Min(paths.Count, 8); index++) visible.Append(paths[index]).Append(" — ").Append(pending[paths[index]]).Append("\r\n");
            if (saved) visible.Append("\r\nComplete remaining-items report: ").Append(report);
            else if (paths.Count > 8) visible.Append("There are ").Append(paths.Count - 8).Append(" additional items. The remaining-items report could not be written. Restore access, then retry.");
            return new UninstallPendingException(visible.ToString()) { PendingCount = pending.Count };
        }
        internal static void CheckUnlocked(string path)
        {
            // Shared readers that permit deletion are fine. Only Win32 sharing /
            // lock violations receive a bounded queue retry; access denial never
            // waits per file and never changes permissions or readonly attributes.
            UninstallRegistration.PlainPath(path);
            using (SafeFileHandle check = CreateFile(Package.Extended(path), 0x00010000, 7, IntPtr.Zero, 3, 0, IntPtr.Zero))
                if (check.IsInvalid)
                {
                    int code = Marshal.GetLastWin32Error(); if (code == 2 || code == 3) return;
                    Win32Exception error = new Win32Exception(code);
                    if (code == 5) throw new UnauthorizedAccessException("The current user lacks delete permission. The file was preserved.", error);
                    throw new IOException("The file cannot be removed yet. Close programs using it, then retry.", error);
                }
        }
        internal static void TryEmpty(string folder)
        {
            if (!Exists(folder)) return;
            UninstallRegistration.PlainPath(folder);
            using (IEnumerator<string> entries = Directory.EnumerateFileSystemEntries(Package.Extended(folder)).GetEnumerator())
                if (entries.MoveNext()) return;
            Directory.Delete(Package.Extended(folder), false);
        }
        private static string FinalPath(string folder)
        {
            using (SafeFileHandle handle = CreateFile(Package.Extended(folder), 0, 7, IntPtr.Zero, 3, 0x02000000, IntPtr.Zero))
            {
                if (handle.IsInvalid) throw new IOException("The dependency link could not be verified.");
                StringBuilder value = new StringBuilder(32768); uint length = GetFinalPathNameByHandle(handle, value, (uint)value.Capacity, 0);
                if (length == 0 || length >= value.Capacity) throw new IOException("The dependency link target could not be verified.");
                string path = value.ToString(); return path.StartsWith(@"\\?\") ? path.Substring(4).TrimEnd('\\') : path.TrimEnd('\\');
            }
        }
        private static void RemoveShortcuts(UninstallContext context)
        {
            RemoveShortcuts(context, Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),
                Environment.GetFolderPath(Environment.SpecialFolder.Programs));
        }
        internal static void RemoveShortcuts(UninstallContext context, string desktop, string programs)
        {
            List<string> paths = new List<string>();
            // A stop shortcut is named in the display language of the install
            // that made it; ownership is still decided by its target below.
            List<string> patterns = new List<string> { "DeepSteam*.lnk", "Stop DeepSteam*.lnk", "\u5173\u95ed DeepSteam*.lnk" };
            foreach (string name in SetupText.All("shortcut.stopName")) patterns.Add(InstallerForm.ShortcutFileName(name).Replace(".lnk", "*.lnk"));
            HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string pattern in patterns)
                foreach (string file in Directory.GetFiles(desktop, pattern)) if (seen.Add(file)) paths.Add(file);
            string menu = Path.Combine(programs, "DeepSteam-" + context.Id.Substring(0, 8));
            paths.Add(Path.Combine(menu, "Uninstall DeepSteam.lnk"));
            foreach (string file in paths)
            {
                if (!File.Exists(file)) continue; UninstallRegistration.PlainPath(file);
                string target, arguments;
                // A shortcut that cannot be read is not provably ours: keep it.
                try { ShellLink.Read(file, out target, out arguments); }
                catch (COMException) { continue; }
                catch (UnauthorizedAccessException) { continue; }
                bool match = String.Equals(target, Path.Combine(context.Root, "DeepSteam.exe"), StringComparison.OrdinalIgnoreCase) && (arguments == "--launch" || arguments == "--stop");
                match = match || (String.Equals(target, Path.Combine(context.Root, "Uninstall-DeepSteam.exe"), StringComparison.OrdinalIgnoreCase) && String.Equals(file, Path.Combine(menu, "Uninstall DeepSteam.lnk"), StringComparison.OrdinalIgnoreCase));
                if (match) File.Delete(file);
            }
            TryEmpty(menu);
        }
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern SafeFileHandle CreateFile(string name, uint access, uint share, IntPtr security, uint disposition, uint flags, IntPtr template);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern uint GetFinalPathNameByHandle(SafeFileHandle handle, StringBuilder value, uint count, uint flags);
    }

    // Unicode-safe .lnk files. WScript.Shell saves through the ANSI code page, so
    // a shortcut named in another script than the system locale's could not be
    // saved or read; IShellLinkW and IPersistFile keep every name intact.
    internal static class ShellLink
    {
        [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
        private class CShellLink { }

        [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
        private interface IShellLinkW
        {
            void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file, int max, IntPtr data, int flags);
            void GetIDList(out IntPtr list);
            void SetIDList(IntPtr list);
            void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder name, int max);
            void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string name);
            void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder dir, int max);
            void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string dir);
            void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder args, int max);
            void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string args);
            void GetHotkey(out short hotkey);
            void SetHotkey(short hotkey);
            void GetShowCmd(out int show);
            void SetShowCmd(int show);
            void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder path, int max, out int index);
            void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string path, int index);
            void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string path, int reserved);
            void Resolve(IntPtr window, int flags);
            void SetPath([MarshalAs(UnmanagedType.LPWStr)] string file);
        }

        internal static void Save(string file, string target, string arguments, string workingDirectory, string description, string icon)
        {
            IShellLinkW link = (IShellLinkW)new CShellLink();
            try
            {
                link.SetPath(target);
                link.SetArguments(arguments ?? "");
                link.SetWorkingDirectory(workingDirectory ?? "");
                link.SetDescription(description ?? "");
                if (!String.IsNullOrEmpty(icon)) link.SetIconLocation(icon, 0);
                ((System.Runtime.InteropServices.ComTypes.IPersistFile)link).Save(file, true);
            }
            finally { Marshal.FinalReleaseComObject(link); }
        }

        // Reads only the target and arguments; never resolves or touches the target.
        internal static void Read(string file, out string target, out string arguments)
        {
            IShellLinkW link = (IShellLinkW)new CShellLink();
            try
            {
                ((System.Runtime.InteropServices.ComTypes.IPersistFile)link).Load(file, 0);
                StringBuilder value = new StringBuilder(32768);
                link.GetPath(value, value.Capacity, IntPtr.Zero, 0x4);
                target = value.ToString();
                value.Length = 0;
                link.GetArguments(value, value.Capacity);
                arguments = value.ToString();
            }
            finally { Marshal.FinalReleaseComObject(link); }
        }
    }

    internal sealed class KillJob : IDisposable
    {
        private IntPtr handle;
        internal KillJob()
        {
            handle = CreateJobObject(IntPtr.Zero, null);
            if (handle == IntPtr.Zero) throw new Win32Exception(Marshal.GetLastWin32Error());
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
            limits.BasicLimitInformation.LimitFlags = 0x00002000; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            int size = Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION));
            IntPtr pointer = Marshal.AllocHGlobal(size);
            try
            {
                Marshal.StructureToPtr(limits, pointer, false);
                if (!SetInformationJobObject(handle, 9, pointer, (uint)size)) throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            catch { Dispose(); throw; }
            finally { Marshal.FreeHGlobal(pointer); }
        }

        internal void Add(Process process)
        {
            if (!AssignProcessToJobObject(handle, process.Handle)) throw new Win32Exception(Marshal.GetLastWin32Error(), "A safely cancelable installation process could not be created.");
        }

        public void Dispose()
        {
            if (handle == IntPtr.Zero) return;
            CloseHandle(handle);
            handle = IntPtr.Zero;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_BASIC_LIMIT_INFORMATION
        {
            public long PerProcessUserTimeLimit;
            public long PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize;
            public UIntPtr MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass;
            public uint SchedulingClass;
        }
        [StructLayout(LayoutKind.Sequential)]
        private struct IO_COUNTERS
        {
            public ulong ReadOperationCount, WriteOperationCount, OtherOperationCount;
            public ulong ReadTransferCount, WriteTransferCount, OtherTransferCount;
        }
        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        {
            public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
            public IO_COUNTERS IoInfo;
            public UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed;
        }
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr CreateJobObject(IntPtr attributes, string name);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool SetInformationJobObject(IntPtr job, int infoClass, IntPtr info, uint length);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool CloseHandle(IntPtr handle);
    }
}
