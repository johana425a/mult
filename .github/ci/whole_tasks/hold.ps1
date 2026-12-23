# Opens every new or changed file for a moment, as some virus scanners do. Nobody can move, replace or delete it meanwhile.
param([Parameter(Mandatory = $true)][string]$Folders, [int]$Milliseconds = 300, [string]$Log = 'C:\tmp\e2e\hold.log', [string]$Keep = '', [int]$Share = 3)
Add-Type -TypeDefinition @'
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Win32.SafeHandles;

public static class Holder
{
    public static int Held, Refused, Lost, Share = 3;
    public static System.Text.RegularExpressions.Regex Keep;
    public static readonly ConcurrentQueue<string> Kept = new ConcurrentQueue<string>();
    static readonly ConcurrentDictionary<string, byte> open = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
    static readonly List<FileSystemWatcher> watchers = new List<FileSystemWatcher>();

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern SafeFileHandle CreateFileW(string name, uint access, uint share, IntPtr security, uint creation, uint flags, IntPtr template);

    public static void Watch(string folder, int milliseconds)
    {
        FileSystemWatcher watcher = new FileSystemWatcher(folder);
        watcher.IncludeSubdirectories = true;
        watcher.InternalBufferSize = 65536;
        watcher.NotifyFilter = NotifyFilters.FileName | NotifyFilters.LastWrite | NotifyFilters.Size;
        watcher.Created += delegate(object sender, FileSystemEventArgs seen) { Hold(seen.FullPath, milliseconds); };
        watcher.Changed += delegate(object sender, FileSystemEventArgs seen) { Hold(seen.FullPath, milliseconds); };
        watcher.Renamed += delegate(object sender, RenamedEventArgs seen) { Hold(seen.FullPath, milliseconds); };
        watcher.Error += delegate { Interlocked.Increment(ref Lost); };
        watcher.EnableRaisingEvents = true;
        watchers.Add(watcher);
    }

    static async void Hold(string path, int milliseconds)
    {
        byte gone;
        if (!open.TryAdd(path, 0)) return;
        try
        {
            // Read; others may read and write (1 | 2), but not delete (4).
            using (SafeFileHandle file = CreateFileW(@"\\?\" + path, 0x80000000, (uint)Share, IntPtr.Zero, 3, 0, IntPtr.Zero))
            {
                if (file.IsInvalid) { Interlocked.Increment(ref Refused); return; }
                Interlocked.Increment(ref Held);
                bool keep = Keep != null && Keep.IsMatch(path);
                if (keep) Kept.Enqueue(path);
                await Task.Delay(keep ? 3600000 : milliseconds);
            }
        }
        finally { open.TryRemove(path, out gone); }
    }
}
'@
[System.Threading.ThreadPool]::SetMinThreads(32, 32) | Out-Null
[Holder]::Share = $Share
if ($Keep) { [Holder]::Keep = New-Object System.Text.RegularExpressions.Regex $Keep, 'IgnoreCase' }
foreach ($folder in $Folders.Split(';')) { [Holder]::Watch($folder, $Milliseconds); "watching $folder" | Add-Content $Log }
while ($true) {
    Start-Sleep -Seconds 5
    "{0:HH:mm:ss} held {1}, could not open {2}, events lost {3}, kept open: {4}" -f (Get-Date).ToUniversalTime(), [Holder]::Held, [Holder]::Refused, [Holder]::Lost, ([Holder]::Kept.ToArray() -join ', ') | Add-Content $Log
}
