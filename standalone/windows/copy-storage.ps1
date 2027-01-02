# Read only the characteristics needed to schedule a local migration.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z]$')][string]$SourceDrive,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z]$')][string]$TargetDrive
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$WarningPreference = 'SilentlyContinue'

function Get-NyxCopyDisk([string]$Letter) {
    $result = @{number = $null; media = 'Unknown'}
    try {
        $partitions = @(Get-Partition -DriveLetter $Letter)
        if ($partitions.Count -ne 1) { return $result }
        $disk = Get-Disk -Number $partitions[0].DiskNumber
        if ($null -eq $disk.Number) { return $result }
        $result.number = [int]$disk.Number
        if ($disk.BusType -eq 'NVMe') {
            $result.media = 'NVMe'
        } elseif ($disk.BusType -in @('SATA','ATA','SAS') -and $disk.UniqueId) {
            # DeviceId is not guaranteed to be the Windows disk number.
            $devices = @(Get-PhysicalDisk -UniqueId $disk.UniqueId)
            if ($devices.Count -eq 1 -and $devices[0].MediaType -in @('SSD','HDD')) {
                $result.media = [string]$devices[0].MediaType
            }
        }
    } catch {
        # Restricted storage telemetry should never prevent a safe local copy.
    }
    return $result
}

$from = Get-NyxCopyDisk $SourceDrive
$to = if ($SourceDrive -eq $TargetDrive) { $from } else { Get-NyxCopyDisk $TargetDrive }
$available = 0
try {
    $system = Get-CimInstance -ClassName Win32_OperatingSystem -Property FreePhysicalMemory
    $available = [int][Math]::Floor($system.FreePhysicalMemory / 1024)
} catch {}
@{source = $from; target = $to; freeMiB = $available} | ConvertTo-Json -Compress
