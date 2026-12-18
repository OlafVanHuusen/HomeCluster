# Creates application-consistent PVC archives through WSL, stores them in the
# encrypted Restic repository on this PC, and applies the retention policy.
# This is the Windows entry point intended for both manual and scheduled runs.

[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$wslDistro = 'Ubuntu-26.04'
$backupRoot = 'D:\HomeServerBackups'
$stagingDirectory = Join-Path $backupRoot 'home-cluster-staging\current'
$repository = Join-Path $backupRoot 'home-cluster-restic'
$passwordFile = Join-Path $env:LOCALAPPDATA 'HomeClusterBackup\restic-password.dpapi'
$configFile = Join-Path $PSScriptRoot '..\backup\targets.json'
$exporterFile = Join-Path $PSScriptRoot 'export-pvc-backups.py'
$logDirectory = Join-Path $backupRoot 'logs'

function Invoke-Native {
    param(
        [Parameter(Mandatory)]
        [scriptblock] $Command,
        [Parameter(Mandatory)]
        [string] $Description
    )

    & $Command
    if ($LASTEXITCODE -ne 0) {
        throw "$Description failed with exit code $LASTEXITCODE"
    }
}

function ConvertTo-WslPath {
    param([Parameter(Mandatory)][string] $WindowsPath)

    # Forward slashes survive the Windows -> wsl.exe argument boundary.
    $portablePath = $WindowsPath.Replace('\', '/')
    $converted = & wsl.exe -d $wslDistro -- wslpath -a $portablePath
    if ($LASTEXITCODE -ne 0 -or -not $converted) {
        throw "Could not convert Windows path for WSL: $WindowsPath"
    }
    return $converted.Trim()
}

# Windows toast, so a broken backup doesn't go unnoticed for days again
# (2026-12-06 -> 12-16 every run failed silently). Never throws.
function Send-BackupAlert {
    param([Parameter(Mandatory)] [string] $Message)
    try {
        [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
        [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
        $text = [Security.SecurityElement]::Escape($Message)
        $xml = New-Object Windows.Data.Xml.Dom.XmlDocument
        $xml.LoadXml("<toast><visual><binding template='ToastGeneric'><text>Home cluster backup</text><text>$text</text></binding></visual></toast>")
        $appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
        [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show(
            [Windows.UI.Notifications.ToastNotification]::new($xml))
    }
    catch {
        Write-Warning "Could not show the alert: $_"
    }
}

# Newest log that recorded a successful run; catches runs that were killed
# before they could report anything (window closed, shutdown).
function Get-LastSuccessTime {
    $success = Get-ChildItem -LiteralPath $logDirectory -Filter '*-home-cluster-backup.log' |
        Sort-Object Name -Descending |
        Where-Object { Select-String -LiteralPath $_.FullName -Pattern 'Backup completed successfully' -Quiet } |
        Select-Object -First 1
    if ($success) { return $success.LastWriteTime }
    return $null
}

# .NET parses at most 7 fractional digits; restic writes 9.
function ConvertFrom-ResticTime {
    param([Parameter(Mandatory)] [string] $Time)
    return [datetime]($Time -replace '(\.\d{7})\d+', '$1')
}

function Find-Restic {
    $command = Get-Command restic.exe -ErrorAction SilentlyContinue
    if ($command) {
        return $command.Source
    }

    $packageRoot = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages'
    $candidate = Get-ChildItem $packageRoot -Filter 'restic_*_windows_amd64.exe' -Recurse |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1
    if (-not $candidate) {
        throw 'Restic is not installed or could not be found.'
    }
    return $candidate.FullName
}

New-Item -ItemType Directory -Force -Path $logDirectory | Out-Null
$logName = '{0}-home-cluster-backup.log' -f (Get-Date -Format 'yyyyMMdd-HHmmss')
$logFile = Join-Path $logDirectory $logName
$lastSuccess = Get-LastSuccessTime
Start-Transcript -Path $logFile

try {
    if ($lastSuccess -and $lastSuccess -lt (Get-Date).AddHours(-48)) {
        Send-BackupAlert "No successful backup since $($lastSuccess.ToString('yyyy-MM-dd HH:mm')). Trying again now."
    }

    foreach ($requiredPath in @($configFile, $exporterFile, $passwordFile, $repository)) {
        if (-not (Test-Path -LiteralPath $requiredPath)) {
            throw "Required path does not exist: $requiredPath"
        }
    }

    # A failed export must never cause yesterday's files to be backed up as new.
    if (Test-Path -LiteralPath $stagingDirectory) {
        Remove-Item -LiteralPath $stagingDirectory -Recurse -Force
    }
    New-Item -ItemType Directory -Path $stagingDirectory | Out-Null

    $runStart = Get-Date
    $wslExporter = ConvertTo-WslPath $exporterFile
    $wslConfig = ConvertTo-WslPath $configFile
    $wslStaging = ConvertTo-WslPath $stagingDirectory
    & wsl.exe -d $wslDistro -- env `
        'PATH=/home/lclic/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin' `
        python3 $wslExporter --config $wslConfig --output $wslStaging --etcd-snapshot
    $exportExit = $LASTEXITCODE
    # 0 = complete, 3 = partial (save what worked, then alert), else nothing usable.
    if ($exportExit -ne 0 -and $exportExit -ne 3) {
        throw "Export failed with exit code $exportExit"
    }

    $summary = Get-Content -LiteralPath (Join-Path $stagingDirectory 'summary.json') -Raw | ConvertFrom-Json
    $items = @($summary.exported)
    if ($items.Count -eq 0) {
        throw 'Export produced nothing.'
    }
    $onDisk = @(Get-ChildItem -LiteralPath $stagingDirectory -File | Where-Object Name -ne 'summary.json')
    if ($onDisk.Count -ne $items.Count) {
        throw "Staging holds $($onDisk.Count) files, summary lists $($items.Count)."
    }
    foreach ($item in $items) {
        $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $stagingDirectory $item.file)).Hash
        if ($hash -ne $item.sha256.ToUpper()) {
            throw "SHA-256 mismatch for $($item.file)"
        }
    }

    $restic = Find-Restic
    $securePassword = (Get-Content -LiteralPath $passwordFile -Raw).Trim() |
        ConvertTo-SecureString
    $credential = [pscredential]::new('restic', $securePassword)
    $env:RESTIC_PASSWORD = $credential.GetNetworkCredential().Password

    # One snapshot per app (tag = namespace/pvc) and one for etcd, so
    # "restore latest --tag home-cluster-pvc,<ns>/<pvc>" is that app's newest copy.
    foreach ($item in $items) {
        $tag = if ($item.key -eq 'etcd') { 'home-cluster-etcd' } else { "home-cluster-pvc,$($item.key)" }
        Invoke-Native -Description "Restic backup $($item.key)" -Command {
            & $restic -r $repository backup (Join-Path $stagingDirectory $item.file) `
                --host $env:COMPUTERNAME --tag $tag
        }
        $latest = & $restic -r $repository snapshots --json --latest 1 --host $env:COMPUTERNAME --tag $tag |
            ConvertFrom-Json
        if (-not $latest -or (ConvertFrom-ResticTime $latest[0].time) -lt $runStart) {
            throw "Restic has no new snapshot for $($item.key)"
        }
    }
    # Snapshots from before 2026-12-18 hold both apps under the single tag
    # home-cluster-pvc. No new snapshot joins their retention group, so the
    # policy below would keep them forever; drop them after 90 days instead.
    # Parentheses: PowerShell 5.1 passes a JSON array on as ONE object.
    $legacy = @((& $restic -r $repository snapshots --json --host $env:COMPUTERNAME --tag home-cluster-pvc |
        ConvertFrom-Json) |
        Where-Object { @($_.tags).Count -eq 1 -and (ConvertFrom-ResticTime $_.time) -lt (Get-Date).AddDays(-90) })
    if ($legacy.Count -gt 0) {
        Invoke-Native -Description 'Restic forget legacy snapshots' -Command {
            & $restic -r $repository forget @($legacy | ForEach-Object short_id)
        }
    }
    Invoke-Native -Description 'Restic retention/prune' -Command {
        & $restic -r $repository forget --prune --group-by host,tags,paths `
            --keep-daily 7 --keep-weekly 7 --keep-monthly 7 --keep-yearly 7
    }

    if ($exportExit -eq 3) {
        $failed = @($summary.failed | ForEach-Object { "$($_.key): $($_.error)" }) + @($summary.unregistered | ForEach-Object { "$_ not registered" })
        throw "Backup INCOMPLETE (saved: $(($items | ForEach-Object key) -join ', ')). Missing: $($failed -join '; ')"
    }
    Write-Host "Backup completed successfully: $(($items | ForEach-Object key) -join ', ')"
}
catch {
    Send-BackupAlert "Backup FAILED: $($_.Exception.Message) - log: $logFile"
    throw
}
finally {
    Remove-Item Env:\RESTIC_PASSWORD -ErrorAction SilentlyContinue
    Stop-Transcript
}
