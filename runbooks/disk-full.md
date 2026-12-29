# Disk Space Full

## Symptoms
- Disk usage above 95% on any drive.
- Applications fail with "no space left" errors.
- Logs cannot be written.
- Services fail to start.

## Likely causes
1. Log files have grown unbounded.
2. Windows Update cache not cleaned.
3. Temp files accumulation.
4. Backup files or Volume Shadow Copies using space.
5. Large downloads or user files.

## Checks
1. Check usage on each drive.
2. Find large directories: `Get-ChildItem -Recurse | Sort-Object Length -Descending | Select-Object -First 20`.
3. Check Windows Update cache: `C:\Windows\SoftwareDistribution\Download`.
4. Check temp folders: `%TEMP%`, `C:\Windows\Temp`.

## Fix
1. Clear temp files safely.
2. Clean Windows Update cache if safe.
3. Rotate or compress logs.
4. Move large files to another drive.
5. NEVER delete system files to free space.
