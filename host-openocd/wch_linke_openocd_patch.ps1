# Re-apply the WCH-LinkE cold-boot workaround to the Pico SDK OpenOCD tree.
#
# The Raspberry Pi Pico extension's "Update OpenOCD" command replaces
# scripts/target/rp2350.cfg and removes the patch. Run this script afterwards.
#
#   powershell -ExecutionPolicy Bypass -File .\wch_linke_openocd_patch.ps1
#
param([string]$Version = "0.12.0+dev")

$ErrorActionPreference = "Stop"
$targetDir = Join-Path $env:USERPROFILE ".pico-sdk\openocd\$Version\scripts\target"
$cfg = Join-Path $targetDir "rp2350.cfg"
if (-not (Test-Path $cfg)) {
    throw "rp2350.cfg not found: $cfg"
}

$marker = "WCH-LinkE cold-boot workaround (local patch)"
$text = Get-Content $cfg -Raw
if ($text -match [regex]::Escape($marker)) {
    Write-Output "Already patched: $cfg"
    exit 0
}

$backup = "$cfg.orig-wch"
if (-not (Test-Path $backup)) {
    Copy-Item $cfg $backup
    Write-Output "Backup created: $backup"
}

$patch = @'

#
# --- WCH-LinkE cold-boot workaround (local patch) ---------------------------
# WCH-LinkE firmware 2.8 .. 2.23 ignores the 224-bit DORMANT-to-SWD selection
# alert if an earlier DAP_Transfer in the same CMSIS-DAP connection failed.
# When an RP2350 powers up with its debug port in DORMANT state, OpenOCD's
# normal recovery (failed DPIDR read, then the selection alert) therefore ends
# with "Error connecting DP: cannot read IDR" on a true cold boot.
#
# Enable CMSIS-DAP quirk mode for the duration of "dap init" only. The driver
# then re-issues DAP_Connect before each non-reset SWJ sequence, which clears
# the poisoned state before the selection alert. Quirk mode also forces
# packet_count=1, so it is turned off again after the first connect to keep
# normal memory and flash transfers fast.
#
if {[llength [info commands {dap init}]] && [catch {rename {dap init} {dap_init_native}}] == 0} {
    proc {dap init} {} {
        catch {cmsis-dap quirk enable}
        set _wch_rc [catch {uplevel 1 dap_init_native} _wch_res _wch_opts]
        catch {cmsis-dap quirk disable}
        if {$_wch_rc} {
            return -options $_wch_opts $_wch_res
        }
    }
}
'@

Add-Content -Path $cfg -Value $patch -Encoding ascii
Write-Output "Patched: $cfg"
