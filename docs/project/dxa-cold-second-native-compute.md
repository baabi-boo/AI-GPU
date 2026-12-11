# Native compute on the second imported tile

The optional second compute is booked only after the separate readback
receipt pays both actual stock LD terminals and matches the live lease,
epoch, prepare cookie and permitted native tag classes. A public command
first captures its identity in a local queue. The native transfer is a
pulse only when its separate permit is already true; it does not hold a
VALID-dependent native command open while the permission is absent.

An exact abort for a queued descriptor, or a scope loss before native
transfer, produces one typed, identity-matched local cancellation with no
native compute debt. The receipt holds under backpressure and has no stock
LD, K-uop or array payment bits for that canceled command. Earlier stock
readback is a separate paid operation. Cancellation cannot erase work
already transferred to the native owner or qualify an output.

In an out-of-tree RV64 `aigpu-b2-tile` build:

```sh
make -C hw
make wave16-dxa-second-compute-admission W16_IVERILOG=/path/to/iverilog W16_VVP=/path/to/vvp
make wave16-dxa-second-compute W16_VERILATOR=/path/to/verilator
```

The mounted proof compares all 16 signed I32 second-tile values to an
independent calculation from the distinct decoded input bytes. It holds
and pays the separate second tile receipt, while binary stdout still
carries only the first job's original 64-byte result. An explicit exact
abort pays a cancellation and never commits native compute; old-tag and
CRC rejection do not reach compute. The admission leaf separately checks
that a queued command cancels if scope is lost before native transfer.
The mounted test does not inject a post-transfer fault, store the second
tile, create a second host result, or qualify physical hardware.

Configured named source: [`4411287`](https://github.com/baabi-boo/AI-GPU/commit/4411287aca0f7062a0c0064a37f5f6ce49f0becb). See the [machine-readable receipt](evidence/b2-wave-16/w16-dxa-cold-second-native-compute.json).
