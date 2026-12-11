# Helper functions shared by install.ps1 and uninstall.ps1.
# Kept in a module so they can be unit tested with Pester.

Set-StrictMode -Version 3.0

$script:SidSystem = 'S-1-5-18'
$script:SidAdmins = 'S-1-5-32-544'
$script:SidUsers = 'S-1-5-32-545'
$script:SidTrustedInstaller = 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464'
$script:EnvKey = 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment'

function Test-IsAdmin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal $id
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Assert-PsfSignature {
    <# Throws unless the file carries a valid Authenticode signature from the Python Software Foundation. #>
    param([Parameter(Mandatory)][string]$Path)
    $sig = Get-AuthenticodeSignature -FilePath $Path
    if ($sig.Status -ne 'Valid') {
        throw "Authenticode signature on '$Path' is not valid (status: $($sig.Status))."
    }
    # The organisation field must be exactly the PSF, not merely contain the words.
    $org = ($sig.SignerCertificate.Subject -split ',\s*(?=[A-Z]+=)' | Where-Object { $_ -like 'O=*' } |
        ForEach-Object { $_.Substring(2).Trim('"') }) | Select-Object -First 1
    if ($org -ne 'Python Software Foundation') {
        throw "Unexpected signer on '$Path': $($sig.SignerCertificate.Subject)"
    }
}
function Get-PrivatePythonVersion {
    param([Parameter(Mandatory)][string]$Destination)
    $exe = Join-Path $Destination 'tools\python.exe'
    if (-not (Test-Path -LiteralPath $exe)) { return $null }
    $out = & $exe -c 'import platform; print(platform.python_version())' 2>$null
    if ($LASTEXITCODE -ne 0) { return $null }
    return ($out | Select-Object -First 1).Trim()
}

# SHA-256 of each python.org NuGet package the installer accepts. Checked before the
# package is opened; the value for a new version is taken from a download whose SHA-512
# matches the hash NuGet publishes for it (catalog "packageHash").
$script:PythonPackageSha256 = @{
    '3.14.10' = 'f54ba67c9951c3d773ea47d2bb095150c037c399f0423a968bcda22809241784'
}

function Install-PrivatePython {
    <#
    Unpacks the official python.org NuGet package (no installer, no registry
    entries, no PATH changes) into $Destination. The package must match its pinned
    SHA-256, every file must stay inside the target folder, and python.exe and the
    Python DLL must be signed by the Python Software Foundation. Everything happens in a
    staging folder next to $Destination (inside the admin-only program folder), never in
    the user's temp folder. Returns the path to python.exe.
    #>
    param(
        [Parameter(Mandatory)][ValidatePattern('^\d+\.\d+\.\d+$')][string]$Version,
        [Parameter(Mandatory)][string]$Destination,
        [string]$PackageFile
    )
    $exe = Join-Path $Destination 'tools\python.exe'
    if ((Get-PrivatePythonVersion -Destination $Destination) -eq $Version) { return $exe }
    $expected = $script:PythonPackageSha256[$Version]
    if (-not $expected) { throw "No pinned SHA-256 for Python $Version; add it to BiDoctorInstall.psm1." }
    $parent = Split-Path -Parent $Destination
    New-Item -ItemType Directory -Path $parent -Force | Out-Null
    $stage = Join-Path $parent ('.staging-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $stage | Out-Null
    try {
        $package = Join-Path $stage "python.$Version.nupkg"
        if ($PackageFile) {
            Copy-Item -LiteralPath $PackageFile -Destination $package
        }
        else {
            $url = "https://api.nuget.org/v3-flatcontainer/python/$Version/python.$Version.nupkg"
            Write-Host "  Downloading Python $Version"
            [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
            $old = $ProgressPreference
            $ProgressPreference = 'SilentlyContinue'
            try { Invoke-WebRequest -Uri $url -OutFile $package -UseBasicParsing }
            finally { $ProgressPreference = $old }
        }
        $actual = (Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actual -ne $expected) {
            throw "Python package hash mismatch: expected $expected, got $actual. Not installing it."
        }
        Write-Host '  Package hash matches the pinned value'
        $extract = Join-Path $stage 'extract'
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $zip = [IO.Compression.ZipFile]::OpenRead($package)
        try {
            $base = [IO.Path]::GetFullPath($extract + [IO.Path]::DirectorySeparatorChar)
            foreach ($entry in $zip.Entries) {
                $full = [IO.Path]::GetFullPath((Join-Path $extract $entry.FullName))
                if (-not $full.StartsWith($base, [StringComparison]::OrdinalIgnoreCase)) {
                    throw "Python package entry '$($entry.FullName)' points outside the target folder."
                }
            }
        }
        finally { $zip.Dispose() }
        [IO.Compression.ZipFile]::ExtractToDirectory($package, $extract)
        $parts = $Version.Split('.')
        $dll = 'python{0}{1}.dll' -f $parts[0], $parts[1]
        foreach ($f in @('python.exe', $dll)) { Assert-PsfSignature -Path (Join-Path $extract "tools\$f") }
        Write-Host '  Signature check passed (Python Software Foundation)'
        if (Test-Path -LiteralPath $Destination) { Remove-Item -LiteralPath $Destination -Recurse -Force }
        Move-Item -LiteralPath $extract -Destination $Destination
    }
    finally {
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    }
    return $exe
}
function Set-PrivateAcl {
    <# Restricts a folder (and everything inherited below it) to SYSTEM and Administrators. #>
    param([Parameter(Mandatory)][string]$Path)
    $acl = New-Object System.Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($sid in @($script:SidSystem, $script:SidAdmins)) {
        $identity = New-Object System.Security.Principal.SecurityIdentifier $sid
        $rule = New-Object System.Security.AccessControl.FileSystemAccessRule(
            $identity, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
        $acl.AddAccessRule($rule)
    }
    Set-Acl -LiteralPath $Path -AclObject $acl
}

function Test-TrustedOwner {
    <# True if SYSTEM, Administrators or TrustedInstaller owns the item. #>
    param([Parameter(Mandatory)][string]$Path)
    $owner = (Get-Acl -LiteralPath $Path).GetOwner([System.Security.Principal.SecurityIdentifier]).Value
    return $owner -in @($script:SidSystem, $script:SidAdmins, $script:SidTrustedInstaller)
}

function Assert-SafeExistingFolder {
    <#
    Before taking over a folder that already exists, make sure nobody else planted it: a
    standard user can create folders in ProgramData (or C:\) before bi-doctor is installed
    and keep control as their owner. Refuses foreign owners and links (junctions, symbolic
    links) anywhere inside.
    #>
    param([Parameter(Mandatory)][string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return }
    # Walked by hand: Windows PowerShell's -Recurse follows junctions into their targets.
    $items = New-Object System.Collections.Generic.List[object]
    $pending = New-Object System.Collections.Generic.Queue[object]
    $pending.Enqueue((Get-Item -LiteralPath $Path -Force))
    while ($pending.Count) {
        $item = $pending.Dequeue()
        $items.Add($item)
        $isLink = [bool]($item.Attributes -band [IO.FileAttributes]::ReparsePoint)
        if ($item.PSIsContainer -and -not $isLink) {
            Get-ChildItem -LiteralPath $item.FullName -Force -ErrorAction Stop | ForEach-Object { $pending.Enqueue($_) }
        }
    }
    foreach ($item in $items) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "$($item.FullName) is a link (junction or symbolic link). bi-doctor does not use links; remove it and run the installer again."
        }
    }
    foreach ($item in $items) {
        if (-not (Test-TrustedOwner -Path $item.FullName)) {
            $owner = (Get-Acl -LiteralPath $item.FullName).Owner
            throw "$($item.FullName) is owned by $owner, not by Administrators. Someone other than an administrator created it; check it, remove it and run the installer again."
        }
    }
}

function New-PrivateFolder {
    <# Creates a folder already restricted to SYSTEM and Administrators (no window in which
       it has inherited permissions), or restricts an existing, checked one. #>
    param([Parameter(Mandatory)][string]$Path)
    if (Test-Path -LiteralPath $Path) {
        Set-PrivateAcl -Path $Path
        return
    }
    $acl = New-Object System.Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($sid in @($script:SidSystem, $script:SidAdmins)) {
        $identity = New-Object System.Security.Principal.SecurityIdentifier $sid
        $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule(
                    $identity, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
    }
    if ($PSVersionTable.PSEdition -eq 'Desktop') {
        [void][IO.Directory]::CreateDirectory($Path, $acl)  # .NET Framework
    }
    else {
        [void][IO.FileSystemAclExtensions]::Create((New-Object IO.DirectoryInfo $Path), $acl)
    }
}

function Reset-ChildAcl {
    <# Everything below a private folder inherits its permissions again (files planted
       with their own permissions, or left from an older install). #>
    param([Parameter(Mandatory)][string]$Path)
    $icacls = Join-Path $env:SystemRoot 'System32\icacls.exe'
    $children = Join-Path $Path '*'
    if (Get-ChildItem -LiteralPath $Path -Force) {
        & $icacls $children /reset /T /C /Q | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Could not reset permissions below $Path (icacls exit $LASTEXITCODE)." }
    }
}

function Set-ProgramAcl {
    <# A program folder outside Program Files: administrators change it, users only run it. #>
    param([Parameter(Mandatory)][string]$Path)
    $acl = New-Object System.Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true, $false)
    $rules = @(
        @($script:SidSystem, 'FullControl'), @($script:SidAdmins, 'FullControl'),
        @($script:SidUsers, 'ReadAndExecute')
    )
    foreach ($r in $rules) {
        $identity = New-Object System.Security.Principal.SecurityIdentifier $r[0]
        $acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule(
                    $identity, $r[1], 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
    }
    Set-Acl -LiteralPath $Path -AclObject $acl
    Reset-ChildAcl -Path $Path
}

function Get-PrivateAclProblem {
    <# Returns a list of problems with a folder's permissions (empty when correct). #>
    param([Parameter(Mandatory)][string]$Path)
    $acl = Get-Acl -LiteralPath $Path
    $problems = @()
    if (-not (Test-TrustedOwner -Path $Path)) { $problems += "owned by $($acl.Owner)" }
    if (-not $acl.AreAccessRulesProtected) { $problems += 'inherits permissions from parent' }
    $sids = @($acl.Access | Where-Object { $_.AccessControlType -eq 'Allow' } | ForEach-Object {
            $_.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value
        } | Sort-Object -Unique)
    foreach ($sid in $sids) {
        if ($sid -notin @($script:SidSystem, $script:SidAdmins)) { $problems += "grants access to $sid" }
    }
    foreach ($sid in @($script:SidSystem, $script:SidAdmins)) {
        if ($sid -notin $sids) { $problems += "missing access for $sid" }
    }
    return , $problems
}

function Add-PathEntry {
    <# Pure function: returns $PathValue with $Entry appended once (case-insensitive). #>
    param([AllowEmptyString()][string]$PathValue, [Parameter(Mandatory)][string]$Entry)
    $parts = @($PathValue -split ';' | Where-Object { $_ })
    $want = $Entry.TrimEnd('\')
    if (@($parts | Where-Object { $_.TrimEnd('\') -ieq $want }).Count -gt 0) { return ($parts -join ';') }
    return ((@($parts) + $Entry) -join ';')
}

function Remove-PathEntry {
    <# Pure function: returns $PathValue without $Entry (case-insensitive). #>
    param([AllowEmptyString()][string]$PathValue, [Parameter(Mandatory)][string]$Entry)
    $want = $Entry.TrimEnd('\')
    return ((@($PathValue -split ';' | Where-Object { $_ -and $_.TrimEnd('\') -ine $want })) -join ';')
}

function Send-EnvironmentChange {
    if (-not ('BiDoctor.NativeMethods' -as [type])) {
        Add-Type -Namespace BiDoctor -Name NativeMethods -MemberDefinition @'
[DllImport("user32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
public static extern IntPtr SendMessageTimeout(IntPtr hWnd, uint Msg, UIntPtr wParam, string lParam,
    uint fuFlags, uint uTimeout, out UIntPtr lpdwResult);
'@
    }
    $result = [UIntPtr]::Zero
    [void][BiDoctor.NativeMethods]::SendMessageTimeout([IntPtr]0xffff, 0x1A, [UIntPtr]::Zero,
        'Environment', 2, 5000, [ref]$result)
}

function Update-MachinePath {
    <#
    Adds or removes one entry in the machine PATH. Reads and writes the raw
    registry value so variables such as %SystemRoot% are preserved.
    #>
    param([Parameter(Mandatory)][string]$Entry, [switch]$Remove)
    $key = [Microsoft.Win32.Registry]::LocalMachine.OpenSubKey($script:EnvKey, $true)
    try {
        $current = [string]$key.GetValue('Path', '', 'DoNotExpandEnvironmentNames')
        $kind = if ($current) { $key.GetValueKind('Path') } else { [Microsoft.Win32.RegistryValueKind]::ExpandString }
        $new = if ($Remove) { Remove-PathEntry -PathValue $current -Entry $Entry } else { Add-PathEntry -PathValue $current -Entry $Entry }
        if ($new -ne $current) {
            $key.SetValue('Path', $new, $kind)
            Send-EnvironmentChange
            return $true
        }
        return $false
    }
    finally { $key.Close() }
}

function New-BiDoctorShortcut {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Target,
        [string]$Arguments = '',
        [string]$Description = '',
        [string]$WorkingDirectory = '',
        [string]$IconLocation = '',
        [switch]$RunAsAdmin
    )
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut($Path)
    $lnk.TargetPath = $Target
    $lnk.Arguments = $Arguments
    $lnk.Description = $Description
    if ($WorkingDirectory) { $lnk.WorkingDirectory = $WorkingDirectory }
    if ($IconLocation) { $lnk.IconLocation = $IconLocation }
    $lnk.Save()
    [void][Runtime.InteropServices.Marshal]::ReleaseComObject($shell)
    if ($RunAsAdmin) {
        # Shell link header, LinkFlags byte at offset 0x15: 0x20 = RunAsUser ("Run as administrator").
        $bytes = [IO.File]::ReadAllBytes($Path)
        $bytes[0x15] = $bytes[0x15] -bor 0x20
        [IO.File]::WriteAllBytes($Path, $bytes)
    }
}

function Test-ShortcutRunAsAdmin {
    param([Parameter(Mandatory)][string]$Path)
    $bytes = [IO.File]::ReadAllBytes($Path)
    return (($bytes[0x15] -band 0x20) -ne 0)
}

function Get-ShortcutDefinition {
    <# The Start menu shortcuts: the bi-doctor app, and Set Blue Iris user (kept out of the
       app: the password is typed in a console). -Classic adds the shortcuts from before the
       app, which the app now replaces. Every entry runs elevated because data is
       Administrators-only. Windowless entries run pythonw.exe directly (no console
       window); errors show in a message box. #>
    param([switch]$Classic)
    $list = @(
        @{ Name = 'bi-doctor'; Arguments = '--message-box app'; Windowless = $true; Description = 'Dashboard, findings, reports, scan, setup and notes in your browser' }
        @{ Name = 'Set Blue Iris user'; Arguments = '--pause set-credentials'; Description = 'Save the limited Blue Iris user for live camera checks' }
    )
    if ($Classic) {
        $list += @(
            @{ Name = 'Run scan'; Arguments = '--pause scan'; Description = 'Scan Blue Iris, the PC and the cameras for problems' }
            @{ Name = 'Open latest report'; Arguments = '--message-box open'; Windowless = $true; Description = 'Open the most recent bi-doctor report' }
            @{ Name = 'Open dashboard'; Arguments = '--message-box dashboard'; Windowless = $true; Description = 'Graphs over time from the monitor, in your browser' }
            @{ Name = 'Run setup'; Arguments = '--pause setup'; Description = 'Camera tags, location and other options' }
            @{ Name = 'Monitor status'; Arguments = '--pause monitor status'; Description = 'Check that the bi-doctor monitor is running' }
            @{ Name = 'Add note'; Arguments = '--pause note'; Description = 'Add a timestamped note, for example after changing router settings' }
        )
    }
    return $list
}

function Stop-BiDoctorMonitor {
    <#
    .SYNOPSIS
        Stops the monitor cleanly (it saves its last data) and disables its scheduled task.
        Returns the task if there is one, so the caller can enable and start it again.
    #>
    param(
        [Parameter(Mandatory)][string]$DataDir,
        [string]$InstallDir = (Join-Path $env:ProgramFiles 'bi-doctor'),
        [int]$TimeoutSeconds = 30
    )
    $task = Get-ScheduledTask -TaskPath '\bi-doctor\' -TaskName 'Monitor' -ErrorAction SilentlyContinue
    if ($task) { $task | Disable-ScheduledTask | Out-Null }  # no restart by the 5-minute trigger
    $data = Join-Path $DataDir 'data'
    $heartbeat = Join-Path $data 'monitor.heartbeat.json'
    $monitorPid = $null
    if (Test-Path -LiteralPath $heartbeat) {
        try {
            $hb = Get-Content -LiteralPath $heartbeat -Raw | ConvertFrom-Json
            $stopped = $hb.PSObject.Properties['stopped']
            if (-not ($stopped -and $stopped.Value)) { $monitorPid = [int]$hb.pid }
        }
        catch { $monitorPid = $null }
    }
    $proc = if ($monitorPid) { Get-Process -Id $monitorPid -ErrorAction SilentlyContinue } else { $null }
    # Only a Python from this install: a PID from an old heartbeat may belong to another program now.
    if ($proc -and $proc.ProcessName -like 'python*' -and $proc.Path -and $proc.Path.StartsWith($InstallDir, [StringComparison]::OrdinalIgnoreCase)) {
        Set-Content -LiteralPath (Join-Path $data 'monitor.stop') -Value 'stop' -Encoding ASCII
        if (-not $proc.WaitForExit($TimeoutSeconds * 1000)) {
            Stop-Process -Id $monitorPid -Force -ErrorAction SilentlyContinue
        }
    }
    if ($task) { Stop-ScheduledTask -TaskPath '\bi-doctor\' -TaskName 'Monitor' -ErrorAction SilentlyContinue }
    return $task
}

Export-ModuleMember -Function Test-IsAdmin, Assert-PsfSignature, Get-PrivatePythonVersion,
Install-PrivatePython, Set-PrivateAcl, Get-PrivateAclProblem, Add-PathEntry, Remove-PathEntry,
Update-MachinePath, New-BiDoctorShortcut, Test-ShortcutRunAsAdmin, Get-ShortcutDefinition,
Stop-BiDoctorMonitor, Test-TrustedOwner, Assert-SafeExistingFolder, New-PrivateFolder, Reset-ChildAcl,
Set-ProgramAcl
