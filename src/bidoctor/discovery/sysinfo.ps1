# Collects Windows facts used by bi-doctor rules. Read-only. Prints one JSON object.
# Runs with Windows PowerShell 5.1; every section is independent, so a failure in one
# (for example Defender settings without admin rights) does not stop the others.
#
# -FunctionsOnly defines the helper functions below and returns without collecting
# anything; the Pester tests use it to test the decision logic with fake data.
param([switch]$FunctionsOnly)

function Select-DefaultGateway {
    <#
        The default gateway actually in use. Only routes on interfaces that are
        connected and have a real IPv4 address count: a disconnected Wi-Fi adapter can
        keep a stale default route with a lower metric. Lowest route metric plus
        interface metric wins, as in Windows itself.
    #>
    param($Routes, $Interfaces, $Addresses)
    $live = @{}
    foreach ($i in @($Interfaces)) {
        if ($null -eq $i) { continue }
        if ($i.PSObject.Properties['ConnectionState'] -and "$($i.ConnectionState)" -ne 'Connected') { continue }
        $live[[int]$i.ifIndex] = [int]$i.InterfaceMetric
    }
    $withIp = @{}
    foreach ($a in @($Addresses)) {
        if ($null -eq $a -or -not $a.IPAddress) { continue }
        if ("$($a.IPAddress)" -like '169.254.*' -or "$($a.IPAddress)" -like '127.*') { continue }
        $withIp[[int]$a.ifIndex] = $true
    }
    $candidates = @($Routes | Where-Object {
            $_ -and $_.NextHop -and "$($_.NextHop)" -ne '0.0.0.0' -and
            $live.ContainsKey([int]$_.ifIndex) -and $withIp.ContainsKey([int]$_.ifIndex)
        })
    if ($candidates.Count -eq 0) { return $null }
    "$(($candidates | Sort-Object { [int]$_.RouteMetric + $live[[int]$_.ifIndex] } | Select-Object -First 1).NextHop)"
}

function Get-PowerInfo {
    <# Parses `powercfg /getactivescheme` and the STANDBYIDLE query (English output). #>
    param([string]$SchemeText, [string]$SleepText)
    $ac = [regex]::Match("$SleepText", 'Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)')
    [ordered]@{
        scheme_guid = [regex]::Match("$SchemeText", '[0-9a-fA-F]{8}-[0-9a-fA-F-]{27}').Value
        scheme_name = [regex]::Match("$SchemeText", '\(([^)]+)\)').Groups[1].Value
        sleep_after_ac_seconds = if ($ac.Success) { [Convert]::ToInt64($ac.Groups[1].Value, 16) } else { $null }
    }
}

function ConvertTo-FirewallInfo {
    <# One inbound firewall rule, with its program and port filter, as plain data. #>
    param($Rule, $Program, $PortFilter)
    [ordered]@{
        name = "$($Rule.DisplayName)"; action = "$($Rule.Action)"; profile = "$($Rule.Profile)"
        program = $Program; protocol = "$($PortFilter.Protocol)"; local_port = "$($PortFilter.LocalPort)"
    }
}

function Get-SystemEventKind {
    <#
        What a System-log event means for bi-doctor, or $null to skip it.
        Level: 1 critical, 2 error, 3 warning, 4 information. WHEA logs corrected
        errors as warnings and uncorrected ones as errors. Disk-related providers count
        from warning up, so NTFS's routine "volume is healthy" (information) is skipped.
    #>
    param([string]$Provider, [int]$Id, [int]$Level)
    if ($Provider -eq 'Microsoft-Windows-WHEA-Logger') {
        if ($Level -ge 1 -and $Level -le 2) { return 'hardware_error' }
        return 'hardware_corrected'
    }
    if ($Provider -eq 'Display' -and $Id -eq 4101) { return 'display_reset' }
    if ($Provider -in (Get-DiskProvider) -and $Level -ge 1 -and $Level -le 3) { return 'disk_error' }
    $null
}

function Get-DiskProvider {
    # StorPort is not here: it writes to its own log, and asking for it in the System
    # log throws "The parameter is incorrect".
    'disk', 'stornvme', 'storahci', 'Microsoft-Windows-Ntfs'
}

if ($FunctionsOnly) { return }

$ErrorActionPreference = 'SilentlyContinue'
$r = [ordered]@{}

function Try-Section([string]$Name, [scriptblock]$Block) {
    try { $script:r[$Name] = & $Block } catch { $script:r[$Name] = @{ error = $_.Exception.Message } }
}

Try-Section 'os' {
    $o = Get-CimInstance Win32_OperatingSystem
    [ordered]@{
        caption = $o.Caption; version = $o.Version; build = $o.BuildNumber
        last_boot = $o.LastBootUpTime.ToUniversalTime().ToString('o')
        ram_gb = [math]::Round($o.TotalVisibleMemorySize / 1MB, 1)
        commit_limit_gb = [math]::Round($o.TotalVirtualMemorySize / 1MB, 1)
    }
}
Try-Section 'hotfixes' {
    @(Get-HotFix | Where-Object InstalledOn | Sort-Object InstalledOn -Descending | Select-Object -First 5 |
        ForEach-Object { [ordered]@{ id = $_.HotFixID; installed = $_.InstalledOn.ToString('yyyy-MM-dd') } })
}
Try-Section 'cpu' {
    $c = Get-CimInstance Win32_Processor | Select-Object -First 1
    [ordered]@{ name = $c.Name.Trim(); cores = $c.NumberOfCores; threads = $c.NumberOfLogicalProcessors }
}
Try-Section 'gpus' {
    @(Get-CimInstance Win32_VideoController | ForEach-Object {
            [ordered]@{ name = $_.Name; driver = $_.DriverVersion; date = if ($_.DriverDate) { $_.DriverDate.ToString('yyyy-MM-dd') } }
        })
}
Try-Section 'pagefile' {
    $cs = Get-CimInstance Win32_ComputerSystem
    [ordered]@{
        automatic = [bool]$cs.AutomaticManagedPagefile
        files = @(Get-CimInstance Win32_PageFileUsage | ForEach-Object {
                [ordered]@{ path = $_.Name; allocated_mb = $_.AllocatedBaseSize; peak_mb = $_.PeakUsage } })
        settings = @(Get-CimInstance Win32_PageFileSetting | ForEach-Object {
                [ordered]@{ path = $_.Name; initial_mb = $_.InitialSize; maximum_mb = $_.MaximumSize } })
    }
}
Try-Section 'power' {
    Get-PowerInfo -SchemeText ((powercfg /getactivescheme) -join ' ') `
        -SleepText ((powercfg /query SCHEME_CURRENT SUB_SLEEP STANDBYIDLE) -join "`n")
}
Try-Section 'physical_disks' {
    @(Get-PhysicalDisk | ForEach-Object {
            [ordered]@{ name = $_.FriendlyName; media = "$($_.MediaType)"; bus = "$($_.BusType)"; health = "$($_.HealthStatus)"; size_gb = [math]::Round($_.Size / 1GB) }
        })
}
Try-Section 'volumes' {
    @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object {
            [ordered]@{ drive = $_.DeviceID; label = $_.VolumeName; size_gb = [math]::Round($_.Size / 1GB, 1); free_gb = [math]::Round($_.FreeSpace / 1GB, 1) }
        })
}
Try-Section 'system_drive' { $env:SystemDrive }
Try-Section 'defender' {
    $p = Get-MpPreference
    [ordered]@{ exclusion_paths = @($p.ExclusionPath); exclusion_processes = @($p.ExclusionProcess) }
}
Try-Section 'firewall_rules' {
    @(Get-NetFirewallRule -Enabled True -Direction Inbound | Where-Object { $_.DisplayName -match 'blue ?iris' -or $_.Program -match 'BlueIris' } |
        ForEach-Object {
            ConvertTo-FirewallInfo -Rule $_ -Program ($_ | Get-NetFirewallApplicationFilter).Program `
                -PortFilter ($_ | Get-NetFirewallPortFilter)
        })
}
Try-Section 'firewall_profiles' {
    @(Get-NetFirewallProfile | ForEach-Object { [ordered]@{ name = $_.Name; enabled = [bool]$_.Enabled } })
}
# The kind of network the PC is on now (Public, Private, DomainAuthenticated); not its
# name, which can be personal (a Wi-Fi name).
Try-Section 'network_profiles' {
    @(Get-NetConnectionProfile | ForEach-Object { [ordered]@{ category = "$($_.NetworkCategory)"; interface = $_.InterfaceAlias } })
}
Try-Section 'listening' {
    @(Get-NetTCPConnection -State Listen | Where-Object { $_.LocalAddress -in @('0.0.0.0', '::') } |
        Sort-Object LocalPort -Unique | ForEach-Object {
            [ordered]@{ port = $_.LocalPort; process = (Get-Process -Id $_.OwningProcess).ProcessName }
        })
}
Try-Section 'adapters' {
    @(Get-NetAdapter -Physical | ForEach-Object {
            [ordered]@{ name = $_.Name; description = $_.InterfaceDescription; status = "$($_.Status)"; link_speed = $_.LinkSpeed; media = "$($_.PhysicalMediaType)" }
        })
}
Try-Section 'gateway' {
    Select-DefaultGateway `
        -Routes @(Get-NetRoute -DestinationPrefix '0.0.0.0/0' -AddressFamily IPv4) `
        -Interfaces @(Get-NetIPInterface -AddressFamily IPv4 -ConnectionState Connected) `
        -Addresses @(Get-NetIPAddress -AddressFamily IPv4)
}
Try-Section 'timezone' {
    $tz = Get-TimeZone
    [ordered]@{ id = $tz.Id; utc_offset_minutes = [int]$tz.BaseUtcOffset.TotalMinutes; supports_dst = $tz.SupportsDaylightSavingTime }
}
Try-Section 'service' {
    $s = Get-CimInstance Win32_Service | Where-Object { $_.PathName -match 'BlueIris\.exe' } | Select-Object -First 1
    if ($s) {
        # Recovery actions: whether Windows restarts the service after it fails.
        # Unknown ($null) when sc.exe could not read them (no administrator rights).
        $failure = (& sc.exe qfailure $s.Name 2>$null) -join ' '
        $restarts = if ($LASTEXITCODE -eq 0 -and $failure) { $failure -match 'RESTART' } else { $null }
        [ordered]@{ name = $s.Name; state = $s.State; start = $s.StartMode; account = $s.StartName; restarts = $restarts }
    } else { $null }
}
# What is left of Blue Iris 5 after an upgrade to 6: folders, services, firewall rules,
# scheduled tasks and startup entries pointing into a 'Blue Iris 5' folder (paths only).
Try-Section 'bi5_leftovers' {
    $folders = @("$env:ProgramFiles\Blue Iris 5", "${env:ProgramFiles(x86)}\Blue Iris 5") | Where-Object { Test-Path -LiteralPath $_ }
    $services = @(Get-CimInstance Win32_Service | Where-Object { $_.PathName -match 'Blue Iris 5\\' } | ForEach-Object { [ordered]@{ name = $_.Name; state = $_.State; start = $_.StartMode } })
    $firewall = @(Get-NetFirewallApplicationFilter | Where-Object { $_.Program -match 'Blue Iris 5\\' }).Count
    $tasks = @(Get-ScheduledTask | Where-Object { (@($_.Actions | ForEach-Object { $_.Execute }) -join ' ') -match 'Blue Iris 5\\' }).Count
    $startup = 0
    foreach ($k in 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run') {
        if (Test-Path $k) { $startup += @((Get-ItemProperty $k).PSObject.Properties | Where-Object { "$($_.Value)" -match 'Blue Iris 5\\' }).Count }
    }
    [ordered]@{ folders = @($folders); services = $services; firewall_rules = $firewall; tasks = $tasks; startup = $startup }
}
Try-Section 'local_dumps' {
    $k = 'HKLM:\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps\BlueIris.exe'
    if (Test-Path $k) {
        $v = Get-ItemProperty $k
        [ordered]@{ folder = $v.DumpFolder; type = $v.DumpType; count = $v.DumpCount }
    } else { $null }
}
Try-Section 'system_events' {
    # One query per provider, each in its own try: a provider that is missing or
    # rejected on this PC must not hide the others.
    $since = (Get-Date).AddDays(-30)
    $queries = @(@{ ProviderName = 'Microsoft-Windows-WHEA-Logger' }, @{ ProviderName = 'Display'; Id = 4101 }) +
        @(Get-DiskProvider | ForEach-Object { @{ ProviderName = $_; Level = 1, 2, 3 } })
    @(foreach ($q in $queries) {
            $q.LogName = 'System'; $q.StartTime = $since
            try { $found = @(Get-WinEvent -FilterHashtable $q -MaxEvents 200 -ErrorAction Stop) }
            catch { $found = @() }  # includes "No events were found"
            foreach ($e in $found) {
                $kind = Get-SystemEventKind -Provider $e.ProviderName -Id $e.Id -Level $e.Level
                if ($kind) {
                    [ordered]@{ kind = $kind; provider = $e.ProviderName; id = $e.Id; level = [int]$e.Level
                        time = $e.TimeCreated.ToUniversalTime().ToString('o') }
                }
            }
        })
}
Try-Section 'elevated' {
    ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}
$r | ConvertTo-Json -Depth 6 -Compress
