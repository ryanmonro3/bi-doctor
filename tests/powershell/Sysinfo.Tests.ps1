# Pester 5 tests for src\bidoctor\discovery\sysinfo.ps1

BeforeAll {
    $script:Script = Join-Path $PSScriptRoot '..\..\src\bidoctor\discovery\sysinfo.ps1'
    . $script:Script -FunctionsOnly

    function New-Route($If, $Hop, $Metric = 0) { [pscustomobject]@{ ifIndex = $If; NextHop = $Hop; RouteMetric = $Metric } }
    function New-If($If, $Metric = 25, $State = 'Connected') { [pscustomobject]@{ ifIndex = $If; InterfaceMetric = $Metric; ConnectionState = $State } }
    function New-Ip($If, $Ip) { [pscustomobject]@{ ifIndex = $If; IPAddress = $Ip } }
}

Describe 'Select-DefaultGateway' {
    It 'ignores a stale route on a disconnected Wi-Fi adapter with an APIPA address' {
        # The real case that produced a false "router does not answer": Wi-Fi (15) is
        # disconnected but keeps a metric-0 default route; Ethernet (16) is in use.
        $routes = @((New-Route 15 '192.0.2.1' 0), (New-Route 16 '198.51.100.1' 256))
        $ifs = @((New-If 15 0 'Disconnected'), (New-If 16 25))
        $ips = @((New-Ip 15 '169.254.10.10'), (New-Ip 16 '198.51.100.150'))  # pii-allow: synthetic link-local
        Select-DefaultGateway -Routes $routes -Interfaces $ifs -Addresses $ips | Should -Be '198.51.100.1'
    }
    It 'ignores a connected adapter that only has an APIPA address' {
        $routes = @((New-Route 15 '192.0.2.1' 0), (New-Route 16 '198.51.100.1' 256))
        $ifs = @((New-If 15 0), (New-If 16 25))
        $ips = @((New-Ip 15 '169.254.20.20'), (New-Ip 16 '198.51.100.150'))  # pii-allow: synthetic link-local
        Select-DefaultGateway -Routes $routes -Interfaces $ifs -Addresses $ips | Should -Be '198.51.100.1'
    }
    It 'picks the lowest route plus interface metric when two adapters are up' {
        $routes = @((New-Route 1 '192.0.2.1' 0), (New-Route 2 '198.51.100.1' 0))
        $ifs = @((New-If 1 50), (New-If 2 10))
        $ips = @((New-Ip 1 '192.0.2.10'), (New-Ip 2 '198.51.100.10'))
        Select-DefaultGateway -Routes $routes -Interfaces $ifs -Addresses $ips | Should -Be '198.51.100.1'
    }
    It 'ignores on-link routes (next hop 0.0.0.0)' {
        $routes = @((New-Route 1 '0.0.0.0' 0), (New-Route 1 '192.0.2.1' 10))
        Select-DefaultGateway -Routes $routes -Interfaces @(New-If 1) -Addresses @(New-Ip 1 '192.0.2.10') |
            Should -Be '192.0.2.1'
    }
    It 'returns nothing when there is no usable route' {
        Select-DefaultGateway -Routes @() -Interfaces @() -Addresses @() | Should -BeNullOrEmpty
        Select-DefaultGateway -Routes $null -Interfaces $null -Addresses $null | Should -BeNullOrEmpty
        $routes = @(New-Route 15 '192.0.2.1')
        Select-DefaultGateway -Routes $routes -Interfaces @(New-If 15 0 'Disconnected') -Addresses @(New-Ip 15 '192.0.2.5') |
            Should -BeNullOrEmpty
    }
}

Describe 'Get-PowerInfo' {
    It 'reads the scheme and the AC sleep timeout' {
        $scheme = 'Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced) *'
        $sleep = "Current AC Power Setting Index: 0x00000708`nCurrent DC Power Setting Index: 0x00000384"
        $p = Get-PowerInfo -SchemeText $scheme -SleepText $sleep
        $p.scheme_guid | Should -Be '381b4222-f694-41f0-9685-ff5bb260df2e'
        $p.scheme_name | Should -Be 'Balanced'
        $p.sleep_after_ac_seconds | Should -Be 1800
    }
    It 'reports sleep disabled as 0 and unknown output as null' {
        (Get-PowerInfo -SchemeText '' -SleepText 'Current AC Power Setting Index: 0x00000000').sleep_after_ac_seconds | Should -Be 0
        (Get-PowerInfo -SchemeText '' -SleepText 'Aktueller Index: 0x10').sleep_after_ac_seconds | Should -BeNullOrEmpty
    }
}

Describe 'ConvertTo-FirewallInfo' {
    It 'keeps TCP and UDP rules apart' {
        $rule = [pscustomobject]@{ DisplayName = 'Blue Iris'; Action = 'Allow'; Profile = 'Public' }
        $tcp = ConvertTo-FirewallInfo -Rule $rule -Program 'C:\BI\BlueIris.exe' -PortFilter ([pscustomobject]@{ Protocol = 'TCP'; LocalPort = 'Any' })
        $udp = ConvertTo-FirewallInfo -Rule $rule -Program 'C:\BI\BlueIris.exe' -PortFilter ([pscustomobject]@{ Protocol = 'UDP'; LocalPort = 'Any' })
        $tcp.protocol | Should -Be 'TCP'
        $udp.protocol | Should -Be 'UDP'
        $tcp.name | Should -Be 'Blue Iris'
    }
}

Describe 'Get-SystemEventKind' {
    It 'splits WHEA errors into uncorrected and corrected' {
        Get-SystemEventKind -Provider 'Microsoft-Windows-WHEA-Logger' -Id 18 -Level 2 | Should -Be 'hardware_error'
        Get-SystemEventKind -Provider 'Microsoft-Windows-WHEA-Logger' -Id 1 -Level 1 | Should -Be 'hardware_error'
        Get-SystemEventKind -Provider 'Microsoft-Windows-WHEA-Logger' -Id 17 -Level 3 | Should -Be 'hardware_corrected'
    }
    It 'keeps only display driver resets (4101) from Display' {
        Get-SystemEventKind -Provider 'Display' -Id 4101 -Level 3 | Should -Be 'display_reset'
        Get-SystemEventKind -Provider 'Display' -Id 4100 -Level 3 | Should -BeNullOrEmpty
    }
    It 'counts disk events from warning up and skips information' {
        Get-SystemEventKind -Provider 'disk' -Id 7 -Level 2 | Should -Be 'disk_error'
        Get-SystemEventKind -Provider 'stornvme' -Id 11 -Level 3 | Should -Be 'disk_error'
        # Seen live: 34 "volume is healthy" NTFS notices a month, all information.
        Get-SystemEventKind -Provider 'Microsoft-Windows-Ntfs' -Id 98 -Level 4 | Should -BeNullOrEmpty
    }
    It 'skips other providers' {
        Get-SystemEventKind -Provider 'Service Control Manager' -Id 7031 -Level 2 | Should -BeNullOrEmpty
    }
}

Describe 'Whole script on this PC' {
    It 'prints one JSON object with every section, each data or an error' {
        $saved = $env:PSModulePath  # Windows PowerShell must not load PowerShell 7 modules
        try {
            $env:PSModulePath = $null
            $out = & "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $script:Script
        }
        finally { $env:PSModulePath = $saved }
        $line = @($out | Where-Object { "$_".StartsWith('{') })[-1]
        $line | Should -Not -BeNullOrEmpty
        $data = $line | ConvertFrom-Json
        foreach ($name in 'os', 'power', 'volumes', 'gateway', 'timezone', 'firewall_rules', 'listening', 'adapters', 'system_events') {
            $data.PSObject.Properties.Name | Should -Contain $name
        }
        $data.os.caption | Should -Match 'Windows'
        if ($data.gateway) { "$($data.gateway)" | Should -Match '^\d{1,3}(\.\d{1,3}){3}$' }
    }
}
