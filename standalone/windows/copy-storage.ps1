# This script receives one already verified destination file. Never infer the
# target from a source path, drive letter, disk name or device index.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$DestinationFile)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$WarningPreference = 'SilentlyContinue'

function Get-NyxSsdVolume {
    $volumes = @(Get-Volume -FilePath $DestinationFile)
    if ($volumes.Count -ne 1 -or $volumes[0].DriveType -ne 'Fixed' -or
        $volumes[0].HealthStatus -ne 'Healthy') { return }
    $parts = @(Get-Partition -Volume $volumes[0])
    if ($parts.Count -ne 1 -or $null -eq $parts[0].DiskNumber) { return }
    $disks = @(Get-Disk -Number $parts[0].DiskNumber)
    if ($disks.Count -ne 1 -or $disks[0].IsReadOnly -or $disks[0].IsOffline) { return }
    $disk = $disks[0]
    if ($disk.BusType -ne 'NVMe') {
        if (!$disk.UniqueId) { return }
        $physical = @(Get-PhysicalDisk -UniqueId $disk.UniqueId)
        if ($physical.Count -ne 1 -or $physical[0].UniqueId -ne $disk.UniqueId -or
            $physical[0].MediaType -ne 'SSD') { return }
    }
    return $volumes[0]
}

$result = [ordered]@{flush = 'skipped'; retrim = 'skipped'; reason = ''}
try {
    $volume = Get-NyxSsdVolume
    if ($null -eq $volume) {
        $result.reason = 'No unambiguous healthy local SSD'
    } else {
        try {
            $null = Write-VolumeCache -InputObject $volume -ErrorAction Stop
            $result.flush = 'ok'
        } catch { $result.flush = 'failed (' + $_.CategoryInfo.Category + ')' }
        try {
            $null = Optimize-Volume -InputObject $volume -ReTrim -ErrorAction Stop
            $result.retrim = 'ok'
        } catch { $result.retrim = 'failed (' + $_.CategoryInfo.Category + ')' }
    }
} catch { $result.reason = 'Storage query failed (' + $_.CategoryInfo.Category + ')' }
$result | ConvertTo-Json -Compress
