# Collects Windows facts used by bi-doctor rules. Read-only. Prints one JSON object.
# Runs with Windows PowerShell 5.1; every section is independent, so a failure in one
# (for example Defender settings without admin rights) does not stop the others.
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
    $scheme = (powercfg /getactivescheme) -join ' '
    $sleep = (powercfg /query SCHEME_CURRENT SUB_SLEEP STANDBYIDLE) -join "`n"
    $ac = [regex]::Match($sleep, 'Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)')
    [ordered]@{
        scheme_guid = [regex]::Match($scheme, '[0-9a-f]{8}-[0-9a-f-]{27}').Value
        scheme_name = [regex]::Match($scheme, '\(([^)]+)\)').Groups[1].Value
        sleep_after_ac_seconds = if ($ac.Success) { [Convert]::ToInt64($ac.Groups[1].Value, 16) } else { $null }
    }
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
            $app = ($_ | Get-NetFirewallApplicationFilter).Program
            $port = ($_ | Get-NetFirewallPortFilter)
            [ordered]@{ name = $_.DisplayName; action = "$($_.Action)"; profile = "$($_.Profile)"; program = $app; protocol = "$($port.Protocol)"; local_port = "$($port.LocalPort)" }
        })
}
Try-Section 'firewall_profiles' {
    @(Get-NetFirewallProfile | ForEach-Object { [ordered]@{ name = $_.Name; enabled = [bool]$_.Enabled } })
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
    # Only interfaces that are connected and have a real (non-APIPA) IPv4 address: a
    # disconnected Wi-Fi adapter can keep a stale default route with a lower metric.
    $live = @{}
    Get-NetIPInterface -AddressFamily IPv4 -ConnectionState Connected | ForEach-Object { $live[$_.ifIndex] = $_.InterfaceMetric }
    $withIp = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '169.254.*' -and $_.IPAddress -ne '127.0.0.1' } |
        Select-Object -ExpandProperty ifIndex)
    $routes = @(Get-NetRoute -DestinationPrefix '0.0.0.0/0' -AddressFamily IPv4 |
        Where-Object { $live.ContainsKey($_.ifIndex) -and $withIp -contains $_.ifIndex -and $_.NextHop -ne '0.0.0.0' })
    ($routes | Sort-Object { $_.RouteMetric + $live[$_.ifIndex] } | Select-Object -First 1).NextHop
}
Try-Section 'timezone' {
    $tz = Get-TimeZone
    [ordered]@{ id = $tz.Id; utc_offset_minutes = [int]$tz.BaseUtcOffset.TotalMinutes; supports_dst = $tz.SupportsDaylightSavingTime }
}
Try-Section 'service' {
    $s = Get-CimInstance Win32_Service | Where-Object { $_.PathName -match 'BlueIris\.exe' } | Select-Object -First 1
    if ($s) { [ordered]@{ name = $s.Name; state = $s.State; start = $s.StartMode; account = $s.StartName } } else { $null }
}
Try-Section 'local_dumps' {
    $k = 'HKLM:\SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps\BlueIris.exe'
    if (Test-Path $k) {
        $v = Get-ItemProperty $k
        [ordered]@{ folder = $v.DumpFolder; type = $v.DumpType; count = $v.DumpCount }
    } else { $null }
}
Try-Section 'elevated' {
    ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}
$r | ConvertTo-Json -Depth 6 -Compress
