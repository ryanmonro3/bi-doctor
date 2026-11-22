# Helper functions shared by install.ps1 and uninstall.ps1.
# Kept in a module so they can be unit tested with Pester.

Set-StrictMode -Version 3.0

$script:SidSystem = 'S-1-5-18'
$script:SidAdmins = 'S-1-5-32-544'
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
    if ($sig.SignerCertificate.Subject -notmatch 'O="?Python Software Foundation') {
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

function Install-PrivatePython {
    <#
    Unpacks the official python.org NuGet package (no installer, no registry
    entries, no PATH changes) into $Destination and verifies its signature.
    Returns the path to python.exe.
    #>
    param(
        [Parameter(Mandatory)][string]$Version,
        [Parameter(Mandatory)][string]$Destination,
        [string]$PackageFile
    )
    $exe = Join-Path $Destination 'tools\python.exe'
    if ((Get-PrivatePythonVersion -Destination $Destination) -eq $Version) { return $exe }

    $tmp = Join-Path ([IO.Path]::GetTempPath()) ("bidoctor-python-" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $tmp | Out-Null
    try {
        if (-not $PackageFile) {
            $PackageFile = Join-Path $tmp "python.$Version.zip"
            $url = "https://api.nuget.org/v3-flatcontainer/python/$Version/python.$Version.nupkg"
            Write-Host "  Downloading Python $Version"
            $old = $ProgressPreference
            $ProgressPreference = 'SilentlyContinue'
            try { Invoke-WebRequest -Uri $url -OutFile $PackageFile -UseBasicParsing }
            finally { $ProgressPreference = $old }
        }
        $extract = Join-Path $tmp 'extract'
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::ExtractToDirectory($PackageFile, $extract)

        $parts = $Version.Split('.')
        $dll = 'python{0}{1}.dll' -f $parts[0], $parts[1]
        foreach ($f in @('python.exe', $dll)) { Assert-PsfSignature -Path (Join-Path $extract "tools\$f") }
        Write-Host '  Signature check passed (Python Software Foundation)'

        if (Test-Path -LiteralPath $Destination) { Remove-Item -LiteralPath $Destination -Recurse -Force }
        New-Item -ItemType Directory -Path (Split-Path -Parent $Destination) -Force | Out-Null
        Move-Item -LiteralPath $extract -Destination $Destination
    }
    finally {
        Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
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

function Get-PrivateAclProblem {
    <# Returns a list of problems with a folder's permissions (empty when correct). #>
    param([Parameter(Mandatory)][string]$Path)
    $acl = Get-Acl -LiteralPath $Path
    $problems = @()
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
    <# The Start menu shortcuts. Every entry runs elevated because data is Administrators-only. #>
    return @(
        @{ Name = 'Run scan'; Arguments = '--pause scan'; Description = 'Scan Blue Iris, the PC and the cameras for problems' }
        @{ Name = 'Open latest report'; Arguments = '--pause-on-error open'; Description = 'Open the most recent bi-doctor report' }
        @{ Name = 'Run setup'; Arguments = '--pause setup'; Description = 'Camera tags, location and other options' }
        @{ Name = 'Set Blue Iris user'; Arguments = '--pause set-credentials'; Description = 'Save the limited Blue Iris user for live camera checks' }
        @{ Name = 'Monitor status'; Arguments = '--pause monitor status'; Description = 'Check that the bi-doctor monitor is running' }
        @{ Name = 'Add note'; Arguments = '--pause note'; Description = 'Add a timestamped note, for example after changing router settings' }
    )
}

function Stop-BiDoctorMonitor {
    <#
    .SYNOPSIS
        Stops the monitor cleanly (it saves its last data) and disables its scheduled task.
        Returns the task if there is one, so the caller can enable and start it again.
    #>
    param(
        [Parameter(Mandatory)][string]$DataDir,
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
    if ($proc -and $proc.ProcessName -like 'python*') {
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
Stop-BiDoctorMonitor
