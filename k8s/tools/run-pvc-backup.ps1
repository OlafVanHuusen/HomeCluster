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
Start-Transcript -Path $logFile

try {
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

    $wslExporter = ConvertTo-WslPath $exporterFile
    $wslConfig = ConvertTo-WslPath $configFile
    $wslStaging = ConvertTo-WslPath $stagingDirectory
    Invoke-Native -Description 'PVC export' -Command {
        & wsl.exe -d $wslDistro -- env `
            'PATH=/home/lclic/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin' `
            python3 $wslExporter --config $wslConfig --output $wslStaging
    }

    $archives = @(Get-ChildItem -LiteralPath $stagingDirectory -Filter '*.tar.gz' -File)
    if ($archives.Count -eq 0) {
        throw 'PVC export produced no archives.'
    }

    $restic = Find-Restic
    $securePassword = (Get-Content -LiteralPath $passwordFile -Raw).Trim() |
        ConvertTo-SecureString
    $credential = [pscredential]::new('restic', $securePassword)
    $env:RESTIC_PASSWORD = $credential.GetNetworkCredential().Password

    Invoke-Native -Description 'Restic backup' -Command {
        & $restic -r $repository backup $stagingDirectory `
            --host $env:COMPUTERNAME --tag home-cluster-pvc
    }
    Invoke-Native -Description 'Restic retention/prune' -Command {
        & $restic -r $repository forget --prune --group-by host,tags,paths `
            --keep-daily 7 --keep-weekly 7 --keep-monthly 7 --keep-yearly 7
    }
    Invoke-Native -Description 'Restic snapshot verification' -Command {
        & $restic -r $repository snapshots --latest 1 `
            --host $env:COMPUTERNAME --tag home-cluster-pvc
    }

    Write-Host "Backup completed successfully: $($archives.Count) PVC archives"
}
finally {
    Remove-Item Env:\RESTIC_PASSWORD -ErrorAction SilentlyContinue
    Stop-Transcript
}
