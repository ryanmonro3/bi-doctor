# Pester 5 tests for installer\BiDoctorInstall.psm1

BeforeAll {
    Import-Module (Join-Path $PSScriptRoot '..\..\installer\BiDoctorInstall.psm1') -Force -DisableNameChecking
}

Describe 'Add-PathEntry / Remove-PathEntry' {
    It 'appends a new entry' {
        Add-PathEntry -PathValue 'C:\A;C:\B' -Entry 'C:\Tool\bin' | Should -Be 'C:\A;C:\B;C:\Tool\bin'
    }
    It 'is idempotent and case-insensitive, ignoring a trailing slash' {
        $once = Add-PathEntry -PathValue 'C:\A' -Entry 'C:\Tool\bin'
        Add-PathEntry -PathValue $once -Entry 'c:\tool\BIN\' | Should -Be 'C:\A;C:\Tool\bin'
    }
    It 'handles an empty PATH and drops empty segments' {
        Add-PathEntry -PathValue '' -Entry 'C:\X' | Should -Be 'C:\X'
        Add-PathEntry -PathValue 'C:\A;;C:\B;' -Entry 'C:\X' | Should -Be 'C:\A;C:\B;C:\X'
    }
    It 'keeps unexpanded variables' {
        Add-PathEntry -PathValue '%SystemRoot%\system32' -Entry 'C:\X' | Should -Be '%SystemRoot%\system32;C:\X'
    }
    It 'removes every matching entry' {
        Remove-PathEntry -PathValue 'C:\A;C:\Tool\bin;C:\B;c:\tool\bin\' -Entry 'C:\Tool\bin' | Should -Be 'C:\A;C:\B'
    }
    It 'leaves PATH unchanged when the entry is absent' {
        Remove-PathEntry -PathValue 'C:\A;C:\B' -Entry 'C:\Z' | Should -Be 'C:\A;C:\B'
    }
}

Describe 'Shortcuts' {
    BeforeAll { $dir = Join-Path $TestDrive 'lnk'; New-Item -ItemType Directory $dir | Out-Null }

    It 'creates a shortcut with arguments' {
        $p = Join-Path $dir 'plain.lnk'
        New-BiDoctorShortcut -Path $p -Target "$env:SystemRoot\System32\cmd.exe" -Arguments '/c echo hi'
        Test-Path $p | Should -BeTrue
        Test-ShortcutRunAsAdmin -Path $p | Should -BeFalse
        $sh = New-Object -ComObject WScript.Shell
        $sh.CreateShortcut($p).Arguments | Should -Be '/c echo hi'
    }
    It 'sets the Run as administrator flag' {
        $p = Join-Path $dir 'admin.lnk'
        New-BiDoctorShortcut -Path $p -Target "$env:SystemRoot\System32\cmd.exe" -RunAsAdmin
        Test-ShortcutRunAsAdmin -Path $p | Should -BeTrue
    }
    It 'defines the planned shortcuts' {
        (Get-ShortcutDefinition).Name | Should -Be @('bi-doctor', 'Set Blue Iris user')
        $names = (Get-ShortcutDefinition -Classic).Name
        $names | Should -Be @('bi-doctor', 'Set Blue Iris user', 'Run scan', 'Open latest report', 'Open dashboard', 'Run setup', 'Monitor status', 'Add note')
    }
    It 'opens the dashboard and reports without a console window' {
        $quiet = (Get-ShortcutDefinition -Classic | Where-Object { $_.ContainsKey('Windowless') -and $_.Windowless }).Name
        $quiet | Should -Be @('bi-doctor', 'Open latest report', 'Open dashboard')
        Get-ShortcutDefinition -Classic | Where-Object { $_.ContainsKey('Windowless') -and $_.Windowless } | ForEach-Object { $_.Arguments | Should -Match '^--message-box ' }
    }
}

Describe 'Set-PrivateAcl' {
    It 'restricts a folder to SYSTEM and Administrators' {
        if (-not (Test-IsAdmin)) { Set-ItResult -Skipped -Because 'requires an elevated session'; return }
        $d = Join-Path $TestDrive 'private'
        New-Item -ItemType Directory $d | Out-Null
        Get-PrivateAclProblem -Path $d | Should -Not -BeNullOrEmpty
        Set-PrivateAcl -Path $d
        Get-PrivateAclProblem -Path $d | Should -BeNullOrEmpty
        $acl = Get-Acl -LiteralPath $d
        $acl.AreAccessRulesProtected | Should -BeTrue
    }

    It 'creates a new folder already restricted' {
        if (-not (Test-IsAdmin)) { Set-ItResult -Skipped -Because 'requires an elevated session'; return }
        $d = Join-Path $TestDrive 'fresh'
        New-PrivateFolder -Path $d
        Get-PrivateAclProblem -Path $d | Should -BeNullOrEmpty
    }

    It 'resets files planted with their own permissions' {
        if (-not (Test-IsAdmin)) { Set-ItResult -Skipped -Because 'requires an elevated session'; return }
        $d = Join-Path $TestDrive 'planted'
        New-PrivateFolder -Path $d
        $f = Join-Path $d 'x.txt'
        Set-Content -LiteralPath $f -Value 'x'
        $open = New-Object System.Security.AccessControl.FileSecurity
        $open.SetAccessRuleProtection($true, $false)
        $everyone = New-Object System.Security.Principal.SecurityIdentifier 'S-1-1-0'
        $open.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($everyone, 'FullControl', 'Allow')))
        Set-Acl -LiteralPath $f -AclObject $open
        Reset-ChildAcl -Path $d
        (Get-Acl -LiteralPath $f).Access.IdentityReference.Value | Should -Not -Contain 'Everyone'
    }
}

Describe 'Assert-SafeExistingFolder' {
    It 'accepts a missing folder' {
        { Assert-SafeExistingFolder -Path (Join-Path $TestDrive 'nothing-here') } | Should -Not -Throw
    }

    It 'refuses a junction inside the folder' {
        $d = Join-Path $TestDrive 'withlink'
        New-Item -ItemType Directory $d | Out-Null
        $target = Join-Path $TestDrive 'elsewhere'
        New-Item -ItemType Directory $target | Out-Null
        New-Item -ItemType Junction -Path (Join-Path $d 'data') -Target $target | Out-Null
        { Assert-SafeExistingFolder -Path $d } | Should -Throw '*link*'
    }
}

Describe 'Assert-PsfSignature' {
    It 'rejects an unsigned file' {
        $f = Join-Path $TestDrive 'unsigned.exe'
        Set-Content -LiteralPath $f -Value 'not a program'
        { Assert-PsfSignature -Path $f } | Should -Throw
    }
    It 'rejects a file signed by someone else' {
        { Assert-PsfSignature -Path "$env:SystemRoot\System32\notepad.exe" } | Should -Throw
    }
}

Describe 'Launchers' {
    BeforeAll { $installer = Join-Path $PSScriptRoot '..\..\installer' }
    It '<_>.cmd starts Windows PowerShell by full path, without PowerShell 7''s module path' -ForEach 'install', 'uninstall' {
        $text = Get-Content (Join-Path $installer "$_.cmd") -Raw
        $text | Should -Match 'set "PSModulePath="'
        $text | Should -Match '%SystemRoot%\\System32\\WindowsPowerShell\\v1\.0\\powershell\.exe'
        $text | Should -Not -Match '(?m)^powershell\.exe'
        $text | Should -Match "-FilePath '%WINPS%' -Verb RunAs"
    }
    It '<_>.ps1 resets the module path under Windows PowerShell' -ForEach 'install', 'uninstall' {
        $text = Get-Content (Join-Path $installer "$_.ps1") -Raw
        $text | Should -Match "GetEnvironmentVariable\('PSModulePath', 'Machine'\)"
        $text.IndexOf('PSModulePath') | Should -BeLessThan $text.IndexOf('Import-Module')
    }
}