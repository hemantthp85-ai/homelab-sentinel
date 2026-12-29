# High CPU Usage

## Symptoms
- CPU percent above 80% sustained.
- Slow response from applications.
- Fan noise, thermal throttling.

## Likely causes
1. A runaway process (infinite loop, memory leak, crash recovery).
2. Crypto miner or malware.
3. Windows Update or Defender scan running.
4. Database with a heavy query or missing index.
5. Legitimate load spike.

## Checks
1. Identify top CPU consumers: `Get-Process | Sort-Object CPU -Descending | Select-Object -First 10`.
2. Check process start time - recently started processes are suspicious.
3. Compare with historical baseline.
4. Check Event Log for related errors.

## Fix
1. For runaway processes: end the process and investigate the root cause.
2. For scheduled scans: wait or reschedule.
3. For legitimate load: scale up or optimize.
4. Never blindly kill processes - find the cause first.
