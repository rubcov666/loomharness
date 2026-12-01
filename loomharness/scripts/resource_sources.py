"""Small host counter snapshots used at LoomHarness operation boundaries."""

import base64
import ctypes
from functools import lru_cache
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time


WINDOWS_COUNTERS = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$cpu = Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'" -OperationTimeoutSec 3
$memory = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory -OperationTimeoutSec 3
$os = Get-CimInstance Win32_OperatingSystem -OperationTimeoutSec 3
$disk = Get-CimInstance Win32_PerfFormattedData_PerfDisk_PhysicalDisk -Filter "Name='_Total'" -OperationTimeoutSec 3
$drive = [IO.DriveInfo]::new($env:SystemDrive)
$out = @{
    cpu_percent = [double]$cpu.PercentProcessorTime
    memory_available_percent = 100.0*$memory.AvailableBytes/([double]$os.TotalVisibleMemorySize*1024)
    memory_available_mib = [math]::Round($memory.AvailableBytes/1MB, 1)
    commit_percent = 100.0*$memory.CommittedBytes/[double]$memory.CommitLimit
    disk_free_percent = 100.0*$drive.AvailableFreeSpace/[double]$drive.TotalSize
    page_in_per_s = [double]$memory.PagesInputPersec
    page_out_per_s = [double]$memory.PagesOutputPersec
}
if ($null -ne $disk) {
    $out.disk_busy_percent = 100.0-$disk.PercentIdleTime
    $out.disk_read_bps = [double]$disk.DiskReadBytesPersec
    $out.disk_write_bps = [double]$disk.DiskWriteBytesPersec
}
$out | ConvertTo-Json -Compress
"""
WINDOWS_PROBE = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$probe = [PowerShell]::Create().AddScript(@'
""" + WINDOWS_COUNTERS + r"""
'@)
$pending = $probe.BeginInvoke()
if (-not $pending.AsyncWaitHandle.WaitOne(8000)) { [Environment]::Exit(124) }
try {
    $result = $probe.EndInvoke($pending)
    if ($probe.HadErrors -or $result.Count -ne 1) { [Environment]::Exit(1) }
    [Console]::WriteLine([string]$result[0])
} catch { [Environment]::Exit(1) }
"""


def windows(host=None, config=None):
    if host is not None and (not isinstance(host, str) or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.@:%\[\]-]*", host)):
        raise ValueError("Use an OpenSSH host alias or address.")
    payload = base64.b64encode(WINDOWS_PROBE.encode("utf-16-le")).decode("ascii")
    command = ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", payload]
    if host is not None:
        ssh = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=5",
               "-o", "ServerAliveInterval=3", "-o", "ServerAliveCountMax=2"]
        if config:
            ssh += ["-F", str(config)]
        command = [*ssh, "--", host, *command]
    try:
        # The Windows process enforces its own deadline, including after SSH disconnects.
        output = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=16)
    except subprocess.TimeoutExpired:
        return {"error": "probe_timed_out"}
    except OSError:
        return {"error": "probe_unavailable"}
    if output.returncode:
        return {"error": "probe_timed_out" if output.returncode == 124 else "probe_unavailable"}
    try:
        if len(output.stdout) <= 8192:
            result = json.loads(output.stdout.decode("utf-8-sig"))
            if isinstance(result, dict):
                return result
    except (ValueError, UnicodeError):
        pass
    return {"error": "invalid_probe_result"}


@lru_cache(maxsize=1)
def mac_library():
    return ctypes.CDLL("/usr/lib/libSystem.B.dylib")


def mac_cpu():
    lib = mac_library()
    lib.mach_host_self.restype = ctypes.c_uint
    host = lib.mach_host_self()
    ticks = (ctypes.c_uint * 4)()
    count = ctypes.c_uint(len(ticks))
    try:
        if lib.host_statistics(host, 3, ctypes.byref(ticks), ctypes.byref(count)) == 0:
            return sum(ticks), ticks[2]
    finally:
        task = ctypes.c_uint.in_dll(lib, "mach_task_self_").value
        lib.mach_port_deallocate(task, host)
    return None


@lru_cache(maxsize=1)
def disk_libraries():
    framework = "/System/Library/Frameworks/{0}.framework/{0}"
    io = ctypes.CDLL(framework.format("IOKit"))
    cf = ctypes.CDLL(framework.format("CoreFoundation"))
    pointer = ctypes.c_void_p
    cf.CFStringCreateWithCString.argtypes = [pointer, ctypes.c_char_p, ctypes.c_uint]
    cf.CFStringCreateWithCString.restype = pointer
    cf.CFRelease.argtypes = [pointer]
    cf.CFDictionaryGetValue.argtypes = [pointer, pointer]
    cf.CFDictionaryGetValue.restype = pointer
    cf.CFNumberGetValue.argtypes = [pointer, ctypes.c_long, pointer]
    cf.CFNumberGetValue.restype = ctypes.c_bool
    io.IOServiceMatching.argtypes = [ctypes.c_char_p]
    io.IOServiceMatching.restype = pointer
    io.IOServiceGetMatchingServices.argtypes = [ctypes.c_uint, pointer, ctypes.POINTER(ctypes.c_uint)]
    io.IORegistryEntryCreateCFProperty.argtypes = [ctypes.c_uint, pointer, pointer, ctypes.c_uint]
    io.IORegistryEntryCreateCFProperty.restype = pointer
    return io, cf


def mac_disks():
    io, cf = disk_libraries()
    iterator = ctypes.c_uint()
    match = io.IOServiceMatching(b"IOBlockStorageDriver")
    if not match or io.IOServiceGetMatchingServices(0, match, ctypes.byref(iterator)):
        return {}
    keys = [cf.CFStringCreateWithCString(None, key, 0x08000100)
            for key in (b"Statistics", b"Bytes (Read)", b"Bytes (Write)")]
    totals = [0, 0]
    seen = False
    try:
        if not all(keys):
            return {}
        while device := io.IOIteratorNext(iterator):
            try:
                stats = io.IORegistryEntryCreateCFProperty(device, keys[0], None, 0)
                if not stats:
                    continue
                try:
                    values = []
                    for key in keys[1:]:
                        number = cf.CFDictionaryGetValue(stats, key)
                        value = ctypes.c_int64()
                        if number and cf.CFNumberGetValue(number, 4, ctypes.byref(value)):
                            values.append(value.value)
                    if len(values) == 2:
                        seen = True
                        totals = [a + b for a, b in zip(totals, values)]
                finally:
                    cf.CFRelease(stats)
            finally:
                io.IOObjectRelease(device)
    finally:
        for key in filter(None, keys):
            cf.CFRelease(key)
        io.IOObjectRelease(iterator)
    return {"all": (*totals, None)} if seen else {}


def mac_memory():
    proc = subprocess.run(["/usr/bin/memory_pressure", "-Q"], stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=2, check=True)
    match = re.search(rb"System-wide memory free percentage:\s*(\d+)%", proc.stdout)
    return {"memory_available_percent": int(match[1])} if match else {}


def linux_cpu():
    line = Path("/proc/stat").read_text(encoding="ascii").splitlines()[0].split()
    if line[0] == "cpu" and len(line) >= 6:
        ticks = [int(x) for x in line[1:9]]
        return sum(ticks), ticks[3] + ticks[4]
    return None


def linux_disks():
    blocks = {path.name for path in Path("/sys/block").iterdir()
              if not path.name.startswith(("loop", "ram", "dm-", "md"))}
    return {f[2]: (int(f[5])*512, int(f[9])*512, int(f[12]))
            for line in Path("/proc/diskstats").read_text(encoding="ascii").splitlines()
            if len(f := line.split()) >= 13 and f[2] in blocks}


def linux_memory():
    rows = dict(re.findall(r"^(\w+):[ ]*(\d+)\s+kB$", Path("/proc/meminfo").read_text(encoding="ascii"), re.M))
    total, avail = int(rows["MemTotal"]), int(rows["MemAvailable"])
    return {"memory_available_percent": 100 * avail / total, "memory_available_mib": avail / 1024}


def safe(reader, default):
    try:
        return reader()
    except (OSError, ValueError, IndexError, KeyError, AttributeError, subprocess.SubprocessError):
        return default


def local():
    if sys.platform == "win32":
        return windows()
    if sys.platform == "darwin":
        cpu, disks, memory = mac_cpu, mac_disks, mac_memory
    elif sys.platform.startswith("linux"):
        cpu, disks, memory = linux_cpu, linux_disks, linux_memory
    else:
        return {"error": "platform_counters_unavailable"}
    start = time.monotonic()
    before = safe(cpu, None)
    disk_before = safe(disks, {})
    result = safe(memory, {})
    # One short interval per host is shared by the coordinator and workers.
    time.sleep(0.20)
    after = safe(cpu, None)
    disk_after = safe(disks, {})
    elapsed = time.monotonic() - start
    if before and after and (total := after[0] - before[0]) > 0 and after[1] >= before[1]:
        result["cpu_percent"] = 100 * (1 - (after[1]-before[1])/total)
    reads, writes, busy = [], [], []
    for key in sorted(disk_before.keys() & disk_after.keys()):
        old, new = disk_before[key], disk_after[key]
        if all(a >= b for a, b in zip(new[:2], old[:2])):
            reads.append((new[0] - old[0]) / elapsed)
            writes.append((new[1] - old[1]) / elapsed)
        if old[2] is not None and new[2] is not None and new[2] >= old[2]:
            busy.append(min(100, (new[2] - old[2]) / (10*elapsed)))
    if reads:
        result.update(disk_read_bps=sum(reads), disk_write_bps=sum(writes))
    if busy:
        result["disk_busy_percent"] = max(busy)
    return result


def free_space(project):
    total, _, free = shutil.disk_usage(project)
    return 100 * free / total if total else None
