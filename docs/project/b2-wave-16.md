# Wave 16: Memory and tensor transfers

Wave 16 is **in progress**. The historical P246 release tree had 143,988 verified
production lines and 331,687 separate verification lines. The configured
paired second modeled source-window proof ran at [`e915253`](https://github.com/baabi-boo/AI-GPU/commit/e915253a19d17d2c3ae45cb45a05502bb7ffe9b1). The earlier
[banked DXA snapshot](https://github.com/baabi-boo/AI-GPU/commit/5b3f5401630089df45ca76acbbd6dcbd63445e7a) counted 78,991 production and 43,202 verification lines. Wave 16 adds
the backing-memory controller, streaming decompression, and five-dimensional
tensor transfers. The standalone checkpoints do not certify the complete
memory path.

For a proposed completion, check the [separately pinned W16
evidence packet](w16-release-evidence.md). A historical schema check
alone cannot establish approval, complete test populations or log integrity.

The [governance repair receipt](evidence/governance/rtl-export-p06-fixtures.json)
tracks local source/tooling verification only. It does not advance Wave 16
hardware acceptance or any physical gate.

## Experimental cold-pair qualification

The [resumable replay](dxa-cold-pair-replay.md) covers P242–P246 by
default. Opt in to the [P247 failure report](dxa-cold-second-read-failure.md)
and [P248 source revocation](dxa-cold-second-source-error-revoke.md) for
the additional error cases. The one-model smoke command in the same
guide omits the predecessor comparisons.

The [matrix client](../designs/dxa_int8_gemm.md) consumes paired frames
and performs host reduction. A failed read discards the affected multiply.
Even when both source disables succeed, the failed job remains quarantined
until coordinated reset. Source revocation provides no evidence of data
erasure, TMEM retirement or a third job.

## P246: Install and close the paired second modeled source windows

The [paired second source windows](evidence/b2-wave-16/w16-dxa-cold-second-source-windows.json) paid two READ-only stock installs on the original reader slots before the second import took. Actual source reads delivered the exact input bytes. Both separate stock disables paid after the healthy modeled P245 retirement and empty witness. The existing later result media error still withheld retirement and source closure. The 64-byte first-only output and the explicit 200-byte pair stayed byte-identical. No third generation, additional host result, or physical memory qualification was established. See [the exact replay and scope](dxa-cold-second-source-windows.md).

## P245: Retire the paid second modeled TMEM lease

The [paid second tensor-memory retirement](evidence/b2-wave-16/w16-dxa-cold-second-tmem-lease-retire.json) fenced one exact lease after the separate second host result paid. The modeled stock allocator paid a distinct DEALLOC and then an independent empty QUERY; the lower and public receipts paid separately. The retired-row replay raised an upper fault but the same owned stock cleanup paid, without a clean frame or reuse witness. The existing 64-byte first-only output and explicit 200-byte pair stayed byte-identical. No third setup, new host packet, new native data access, hardware approval, or zeroization was established. See [the exact replay and scope](dxa-cold-second-tmem-lease-retire.md).

## P244: Deliver the separate modeled second host result

The [second paid host result](evidence/b2-wave-16/w16-dxa-cold-second-paid-host-result.json) paid one distinct modeled endpoint after the actual read-only and WRITE-only revokes and the successful typed close. The explicit `--framed-results` mode emitted the first and second 64-byte results in one 200-byte envelope; ordinary binary output still held only the first 64 bytes. An already offered packet under late fault drained without a clean envelope. Failed predecessors and a stale host tag could not pay a new packet. This added no native data operation or second lease retirement. See [the exact file ABI and replay](dxa-cold-second-paid-host-result.md).

## P243: Close the second modeled WRITE window

The [second guarded WRITE-window retirement](evidence/b2-wave-16/w16-dxa-cold-second-guarded-result-write-close.json) paid the exact modeled stock WRITE-only revoke after the second verified result and its separate read-only revoke. The booked fault paid the same native cleanup as a typed protocol diagnostic, not success. The close added no data-plane work or host packet; the second allocation remained live and successful stdout still held only the first 64 bytes. See [the exact replay guide](dxa-cold-second-guarded-result-write-close.md).

## P242: Read and verify the second modeled result

The [second guarded result verification](evidence/b2-wave-16/w16-dxa-cold-second-guarded-result-verify.json) paid one modeled read of beat 13 at 0x340 after the exact P241 write and a distinct read-only native permission install. It verified 64 internal bytes against independent signed I32 and all 576 returned physical bits, then paid a read-only revoke. A separate actual modeled read error paid native status 5, verified no bytes, and paid the same scoped revoke. The successful binary still emitted only the original 64-byte packet. This does not revoke the distinct second write grant or deliver a second host result. See [the exact replay guide](dxa-cold-second-guarded-result-verify.md).

## P241: Write the guarded second result beat

The [second guarded result WRITE](evidence/b2-wave-16/w16-dxa-cold-second-guarded-result-write.json) committed one modeled beat at byte address 0x340 after the exact P240 write-only grant. All 576 physical write bits matched a reference built from the independent signed I32 result. The separate modeled media error paid native status 5 without committing; two accepted scoped protocol probes drained without promoting their outcomes to success. Only the original 64-byte packet remained on stdout. This adds no second HBM readback, host result or revoke. See [the exact replay guide](dxa-cold-second-guarded-result-write.md).

## P240: Authorize the second modeled result destination

The [second guarded destination authorization](evidence/b2-wave-16/w16-dxa-cold-second-result-auth.json) paid one exact modeled stock configuration after the distinct P239 result-row load and the original destination's verified retirement. It installed only the second write permission for [0x340, 0x380); its data path remained disconnected. The canceled compute, retired-tag and bad-CRC cases installed nothing. The result remained in the model, and stdout still contained only the original 64-byte result. See [the replay and scope guide](dxa-cold-second-result-auth.md).

## P239: Read back the second computed row from stock tensor memory

The [second stock result-row readback](evidence/b2-wave-16/w16-dxa-cold-second-result-readback.json) paid one actual modeled stock load after P238's paid store. Its 64 bytes matched the prior stock-store data and independent arithmetic for all 16 signed I32 values. The explicit pre-native abort, retired tag and CRC rejection did not reach the second result-row load. Only the original 64-byte result was emitted to stdout. This did not add a second result destination, HBM transfer or host packet. See [the exact replay guide](dxa-cold-second-result-readback.md).

## P238: Store the second computed result in stock tensor memory

The [second stock result writeback](evidence/b2-wave-16/w16-dxa-cold-second-result-writeback.json) paid a stock store acknowledgement and all eight origin-qualified bank bits for the 64-byte second result. All 16 signed I32 values matched independent arithmetic. The exact pre-native abort paid once without a new compute or store; the only successful stdout payload remains the original first result. No second-result HBM transfer or second host output was tested. See [the exact replay guide](dxa-cold-second-result-writeback.md).

## P237: Execute second native compute and retire exact queued aborts

The [second native compute](evidence/b2-wave-16/w16-dxa-cold-second-native-compute.json) matched independent arithmetic for all 16 signed I32 values. An exact explicit abort paid one held local cancellation before native execution, with zero new native compute work. Earlier stock readback still paid. The only successful host output is the unchanged first 64-byte result. See [the exact replay guide](dxa-cold-second-native-compute.md).

## P236: Read the second imported rows from stock tensor memory

The [second import's stock readback](evidence/b2-wave-16/w16-dxa-cold-second-import-readback.json) paid two actual stock LD terminals after the separate second import. All 128 observed bytes matched independent gzip decompression. The alias and CRC failures authorized no second-import stock LDs. The named source is [`56f1636`](https://github.com/baabi-boo/AI-GPU/commit/56f1636d1c7e49bd6cd5c402b972b4181729da72); the 64-byte host result still belongs to the first job. This does not execute a second compute or qualify physical hardware. See [the replay guide](dxa-second-import-stock-readback.md).

## P235: Admit a separate second guarded import

The [second guarded import](evidence/b2-wave-16/w16-dxa-cold-second-import.json) pays after the second stock lease, for a different decoded image and fresh store identity. Both matching stock store ACKs and all 16 modeled bank commit bits qualify. The second lease remains live; this proof does not admit a second compute or second host result. See [the replay guide](dxa-cold-second-import.md).

## P234: Require stock writer origin for the guarded import

The [origin-qualified guarded import](evidence/b2-wave-16/w16-dxa-stock-origin-qualified-import.json) requires the actual stock writer tag in addition to the existing paid ACK, address and data. That earlier opt-in mounted proof preserved the first job and the second lease without admitting a second import. See [the replay guide](dxa-stock-origin-qualified-import.md).

## P233: Carry stock store identity into real bank writeback

The optional [stock store origin proof](evidence/b2-wave-16/w16-tmem-stock-store-origin.json) matched both real stock store tags to 16 bank commits and checked stock load readback. The stores used the same warp, addresses and data, with different tags. That proof did not authorize a mounted import. See [the replay guide](tmem-stock-store-origin.md).

## P232: Attribute modeled bank full writes without changing stock data

The [passive full-write origin witness](evidence/b2-wave-16/w16-tmem-full-write-origin.json) follows accepted nonzero-mask lanes through the real stock serializer, crossbar and ECC SRAM without affecting writes. The test fixture supplies the writer identity; it is not an importer credential. See [the replay guide](tmem-full-write-origin.md).

## P231: Pay a new tensor-memory lease after the second boot

The [second stock tensor-memory lease](evidence/b2-wave-16/w16-dxa-cold-second-stock-lease.json) admits one distinct prepare cookie after the second boot proof is paid. The real stock ALLOC and QUERY completed before the lease was confirmed; that proof did not admit a second import, compute, or result. See [the replay guide](dxa-cold-second-stock-lease.md).

## P230: Authorize a fresh boot image after the paid source close

The [paid source boot rearm](evidence/b2-wave-16/w16-dxa-cold-paid-boot-rearm.json) authorized a second readback-verified image only after the first job's source-close receipt paid. That proof did not admit a second job. See [the replay guide](dxa-cold-paid-boot-rearm.md).

## P229: Verify a second guarded boot image with disjoint tags

The [two-image guarded boot wrapper](evidence/b2-wave-16/w16-hbm3e-guarded-second-boot-image.json) verifies a new image after an exact retirement and lower-idle witness. It never recycles the first tag bank for the second image. See [the replay guide](hbm3e-guarded-second-boot-image.md).

## P228: Retire the cold source after the paid lease close

The [paid cold-source retirement](evidence/b2-wave-16/w16-dxa-cold-paid-source-retirement.json) follows the original stock lease close. All three modeled codec cases paid the separate logical retirement. See [the replay guide](dxa-cold-paid-source-retirement.md).

## P227: Close the cold job's lease after the paid result

The [paid cold-job lease close](evidence/b2-wave-16/w16-dxa-cold-paid-result-lease-retire.json) ties the original completed result to a separate stock tensor-memory release. All three modeled codec cases retained their original payload and paid a close. See [the replay guide](dxa-cold-paid-result-lease-retire.md).

## P226: Retire and reopen an exclusive tensor-memory lease

The [paid tensor-memory close owner](evidence/b2-wave-16/w16-dxa-paid-tmem-lease-close.json) lets a caller release and reopen the fixed stock allocation after deallocation and a separate empty query. This is allocator-level scope, not a second cold tile job. See [the replay guide](dxa-paid-tmem-lease-close.md).

## P225: Reuse a guarded record reader without resetting

The [reusable guarded record service](evidence/b2-wave-16/w16-dxa-guarded-record-reuse.json) reads gzip, raw LZ4 and raw Snappy records in one coordinated reset. It rejects an old lower read tag instead of spending newer read debt. See [the replay guide](dxa-guarded-record-reuse.md).

## P224: Select the cold input codec per request

The [selectable cold codec profile](evidence/b2-wave-16/w16-dxa-selectable-cold-codec-record.json) uses one optional model build to request gzip, raw LZ4, or raw Snappy. All three returned the expected 16 values in separate runs; malformed inputs returned no payload. See [the replay guide](dxa-selectable-cold-codec-record.md).

## P223: Import checked raw LZ4 and Snappy records

The [checked raw input profiles](evidence/b2-wave-16/w16-dxa-checked-raw-cold-records.json) run LZ4 or Snappy through the guarded source, stock tensor memory and result delivery. Both valid inputs returned all 16 expected values. Changed and truncated blocks returned no payload. See [the replay guide](dxa-checked-raw-cold-records.md).

## P222: Select either of two guarded output slots

The [optional destination selector](evidence/b2-wave-16/w16-dxa-cold-destination-slots.json) books either of two fixed guarded output slots. Both modeled PHY lanes returned the same independently checked result, with no traffic to the unselected slot. A failed lane-1 destination write returned no bytes. See [the replay guide](dxa-cold-destination-slots.md).

## P221: Deliver the verified guarded result after stock close

The [optional paid-result port](evidence/b2-wave-16/w16-dxa-cold-paid-result.json) lets a file caller receive the actual guarded tile result after verification and the stock write close. Sixteen signed 32-bit values matched an independent calculation. Neither a bad CRC nor a failed output write emitted payload bytes. See [the replay guide](dxa-cold-paid-result.md).

## P220: Retire the grant after a paid output WRITE error

The [modeled output WRITE fault](evidence/b2-wave-16/w16-dxa-cold-output-write-error.json) pays the held failure from the stock tile, then closes the write grant without starting verification. The failed destination word is not committed. See [the replay guide](dxa-cold-output-write-error.md).

## P219: Run the guarded tile from an ordinary gzip file

The [file-fed K-pair simulator](evidence/b2-wave-16/w16-dxa-cold-kpair-host-sim.json) runs the optional guarded tile from an ordinary gzip file and empty modeled media. The valid file paid all seven host receipts, verified 64 result bytes and closed the write grant. A CRC trailer fault stopped before compute or output. See [the replay guide](dxa-cold-kpair-host-sim.md).

## P218: Compose an optional guarded cold K-pair product tile

The [optional guarded cold tile](evidence/b2-wave-16/w16-dxa-guarded-cold-product-tile.json) composes source upload, stock TMEM, export and verified close behind the product interface, without exposing the raw guard or allocation authority. See [the replay guide](dxa-guarded-cold-product-tile.md).

## P217: Upload and verify input through the stock guard before importing

The [guarded cold source upload](evidence/b2-wave-16/w16-dxa-guarded-cold-source-upload.json) uses real accepted source writes and verification reads through a fifth client of the modeled memory controller. The original import waits for the paid boot report and settled mount. See [the replay guide](dxa-guarded-cold-source-upload.md).

## P216: Earn the tensor-memory lease through real stock receipts

The [stock TMEM lease](evidence/b2-wave-16/w16-dxa-stock-tmem-lease.json) gates the guarded export service on an actual ALLOC, a separate exact QUERY and a paid setup report. The mounted service no longer infers allocation from a testbench hierarchy probe. See [the replay guide](dxa-stock-tmem-lease.md).

## P215: Compose guarded export and cleanup in reusable RTL

The [reusable guarded export service](evidence/b2-wave-16/w16-dxa-guarded-export-service.json) now owns the original export, readback and window-close wiring inside production RTL. Its optional mounted replay also checked the early write-media opt-out. See [the replay guide and scope](dxa-guarded-export-service.md).

## P214: Retire the write grant after an accepted early write-media error

The [paid write-media close](evidence/b2-wave-16/w16-dxa-paid-write-media-close.json) retires the original write window after acceptance of a matching early media failure, without issuing readback or turning failure into success. See [the replay guide and scope](dxa-paid-write-media-close.md).

## P213: Retire the earlier write grant after a verified readback error

The [verified read-error close](evidence/b2-wave-16/w16-dxa-verified-read-error-close.json) can also retire the earlier write window after acceptance of an identity-matched readback error, without changing the failed report. See [the replay guide and scope](dxa-verified-read-error-close.md).

## P212: Retire the earlier write grant after a matched result pays

The [verified write-window close](evidence/b2-wave-16/w16-dxa-verified-write-close.json) preserves the earlier write grant through the accepted matching verification report and then pays the separate stock write-window revoke. See [the replay guide and scope](dxa-verified-write-close.md).

## P211: Revoke the verified readback window before reporting

The [opt-in readback close-out](evidence/b2-wave-16/w16-dxa-readback-revoke.json) pays the actual HBM read-window revoke response before reporting verification. The earlier install and read evidence stay intact. See [the replay guide and limits](dxa-readback-revoke.md).

## P210: Preserve the paid TMEM retirement route in generic synthesis

The [mapped TMEM retirement repair](evidence/b2-wave-16/w16-dxa-tmem-paid-route.json) preserves acceptance of a valid paid import identity in generic synthesis. The protected result export and verification cases repeat on the repaired RTL. See [the replay guide](dxa-tmem-paid-route.md).

## P209: Connect the physical handoff and booked POST writer

The [connected handoff and POST writer](evidence/b2-wave-16/w16-dxa-handoff-post-transport.json) blocks warm admission until the original cold write handoff is paid. The connected directed and mapped cuts preserve the booked response owner. See [the replay guide and limits](dxa-handoff-post-transport.md).

## P208: Claim the initial scoped writer from the paid activation

The [initial scoped writer claim](evidence/b2-wave-16/w16-dxa-scoped-writer-route-claim.json) uses the paid retained activation, exact prior retirement and the idle original writer. The mounted check withheld authority for eight samples, then accepted one route claim. See [the replay guide](dxa-scoped-writer-route-claim.md).

## P207: Restore mapped warm handoff and checked descriptor ingress

The [mapped handoff and ingress repairs](evidence/b2-wave-16/w16-dxa-mapped-ingress-chain.json) restore two independent paths: the paid cold-to-warm writer switch and the checked descriptor fetch. See [the replay guide and proof limits](dxa-mapped-ingress-chain.md).

## P206: Compose the shared POST writer and repair mapped B retirement

The [shared POST writer](evidence/b2-wave-16/w16-dxa-shared-post-writer.json) selects return readiness from the booked lane. Its directed mounted case held the original scoped response despite eager wrong-lane readiness. Separate mapped checks prove that both writer entry points can pay a known AXI-Lite response. See [the replay guide and limits](dxa-shared-post-writer.md).

## P205: Expose the actual raw dispatch

The [public dispatch observation](evidence/b2-wave-16/w16-dxa-dispatch-observation.json) distinguishes a genuine held dispatch from acceptance. With test-only backpressure, the mounted case held an original offer for eight edges and accepted it once. See [the directed tests and replay guide](dxa-dispatch-observation.md).

## P204: Expose actual original retirement observation

The [public retirement observation](evidence/b2-wave-16/w16-dxa-retire-observation.json) distinguishes a real stock retirement from a paid original result that cannot release its slot. See [the directed tests and replay guide](dxa-retire-observation.md).

## P203: Expose actual stage observation

The [public stage observation](evidence/b2-wave-16/w16-dxa-stage-observation.json) distinguishes a genuine held offer from a stage acceptance. The optional mounted test held an exact stage with READY low, then resumed one genuine transfer. See [the observation and replay guide](dxa-stage-observation.md).

## P202: Use public checked ledger evidence

The [checked ledger witnesses](evidence/b2-wave-16/w16-dxa-checked-ledger-witness.json) supply the real scoped POST gate and retained host lookup. The optional model withheld a POST with both stock stages paid but the second ledger receipt absent. See [the witness and replay guide](dxa-checked-ledger-witness.md).

## P201: Retain accepted writer response ownership

The [writer debt-lane controller](evidence/b2-wave-16/w16-dxa-post-writer-debt-lane.json) routes the held response to the requester that actually booked it. A new prospective warm selection did not steal the old scoped response in the mounted model. See [the acceptance and replay guide](dxa-post-writer-debt-lane.md).

## P200: Integrate the scoped AXI-Lite writer

The [tracked scoped AXI-Lite writer](evidence/b2-wave-16/w16-dxa-tracked-axil-writer.json) now uses the same registered split-write implementation for bounded POST and the original fixed transport. Both the mounted proof and the separate real cold simulator passed. See [the writer and compatibility guide](dxa-tracked-axil-writer.md).

## P199: Integrate one shared POST controller

The [tracked shared POST controller](evidence/b2-wave-16/w16-dxa-tracked-post-owner.json) now supplies the bounded and reusable owners through one RTL state-machine implementation. The optional configured proof matched all 18 prior mounted outcomes. See [the replay and compatibility guide](dxa-tracked-post-owner.md).

## P198: Rearm the same scoped POST owner and retire the fifth pair

The [rearmed scoped POST](evidence/b2-wave-16/w16-dxa-rearmed-scoped-post.json) reused the existing modeled writer and owner for the fifth pair, then actually retired 576 and 640 in the healthy run. See [the verified scope and failure case](dxa-rearmed-scoped-post.md).

## P197: Stage the fifth modeled window behind an exact settled drain fence

The [settled generation drain fence](evidence/b2-wave-16/w16-dxa-fifth-generation-fence.json) bounded a fifth modeled window against the real previous fourth retirements. Checked staging reached 576 and 640; stock qualification and retirement stayed at 512. See [the exact scope](dxa-fifth-generation-fence.md).

## P196: Drive scoped POST and original reconciliation from C++

The [reusable scoped C++ POST client](evidence/b2-wave-16/w16-dxa-scoped-post-client.json) drove the fourth modeled POST after actual checked intake and observed the original host results and stock retirement separately. See [the client contract and proof](dxa-scoped-post-client.md).

## P195: Publish a scoped fourth POST and retire its original jobs

The [scoped fourth POST](evidence/b2-wave-16/w16-dxa-scoped-fourth-post.json) used the same stock split writer to publish tail 512, then paid the actual original results and retired 448 and 512 in the healthy modeled run. See [the measured scope](dxa-scoped-fourth-post.md).

## P194: Reuse the protected lifecycle through a fourth modeled staging window

The [reused protected warm lifecycle](evidence/b2-wave-16/w16-dxa-reusable-warm-lifecycle.json) opened a fourth modeled metadata generation and staged 448 and 512 after real guarded writes and checked reads. The qualified and retired frontiers stayed at 384. See [the measured scope](dxa-reusable-warm-lifecycle.md).

## P193: Allocate checked generation windows before protected rotate

The [prospective generation allocator](evidence/b2-wave-16/w16-dxa-generation-windows.json) mounted in front of the original protected rotate path and verified three contiguous, actually activated windows. It refused stale, gapped, aliased and over-capacity proposals without starting the lower transaction. See the [configuration and limits](dxa-generation-windows.md).

## P192: Drive third POST and retirement through a typed client

The [typed third host client](evidence/b2-wave-16/w16-dxa-typed-third-client.json) issued the modeled third POST and observed the genuine original completions and retirements at 320 and 384. It uses separate actual activation, checked stage, POST, host grant and retirement witnesses. See the [typed client guide](../../sw/runtime/include/experimental/DXA_THIRD_POST_CLIENT.md).

## P191: Dispatch and retire the third protected pair

The [third-page stock POST proof](evidence/b2-wave-16/w16-dxa-third-post.json) posted, dispatched and retired tickets 320 and 384 without another reset. A first-job completion-write error instead kept both slots owned and prevented ticket 384 from dispatching. See the [third POST guide](third-protected-page-post.md).

## P190: Prepare a third protected page without reset

The [repeat protected metadata proof](evidence/b2-wave-16/w16-dxa-repeat-metadata.json) reopened a third modeled descriptor page without a reset and staged tickets 320 and 384. Qualification and retirement stayed at 256: the new jobs did not dispatch. A failed replacement write kept the page closed, and a separate failed metadata read denied new staging and retry. See the [repeat lifecycle guide](repeat-protected-metadata.md).

## P189: Verify generation-local drain from actual acceptance

The [generation drain ledger](evidence/b2-wave-16/w16-dxa-generation-ledger.json) independently observed accepted stock work on the cold and warm pages. A genuine matched warm completion error did not earn a new clean seal. A control hid one real retirement only from the ledger: stock still reached ticket 256, but the ledger retained the prior seal at 128. See the [ledger guide](generation-drain-ledger.md).

## P188: Drive the warm path through a typed host client

The [typed warm host client](evidence/b2-wave-16/w16-dxa-warm-client.json) drove the actual optional modeled rollover and both replacement jobs through genuine accepted receipts. The client kept page activation, POST authorization, original completion, and each stock retirement separate. A reload error issued no new jobs; a completion write error preserved the original reported service without reusing the slot. See the [client guide](../../sw/runtime/include/experimental/DXA_WARM_CLIENT.md).

## P187: Post and retire both replacement descriptors

The [warm-page POST proof](evidence/b2-wave-16/w16-dxa-warm-post.json) dispatched and retired both replacement jobs without another reset. The genuine HI write advanced the stock queue while B was held, but the original warm host retirement remained blocked until the typed POST receipt was accepted. A matched original completion B error left the first replacement slot owned and the younger job undispatched. See the [warm POST guide](guarded-warm-post.md).

## P186: Replace a protected descriptor page without reset

The [guarded metadata rollover proof](evidence/b2-wave-16/w16-dxa-metadata-warm.json) replaced the 256-byte descriptor page without reset. It kept both old jobs and their held completion receipts live until they retired, paid a real read-window revoke, wrote four replacement codewords, and paid a separate read reinstall. Only acceptance of the held activation receipt admitted the two replacement descriptors. A matched failed third replacement write preserved the two paid writes without reopening the page. The new descriptors were staged, not submitted. See the [rollover guide](guarded-metadata-rollover.md).

## P185: Run actual INT8 compute from a guarded DXA transfer

The [guarded DXA-to-INT8 proof](evidence/b2-wave-16/w16-dxa-lmem64-tmem-i8.json) moved modeled stock CTA0 local-memory data into native tensor memory and ran the stock signed 4×4×8 array without a host operand copy. Two input cases matched all 16 independently scored I32 cells; the original slot B report was held for four cycles before acceptance. Rank-two input, an original completion-write error and an original source ECC failure performed no optional import or compute. See the [integration guide](guarded-lmem-int8.md).

## P184: Exercise actual stock SECDED correction and detection

The [modeled SECDED proof](evidence/b2-wave-16/w16-dxa-modeled-ecc.json) exercised the actual stock ECC result on paid payload reads. One altered bit was corrected and both selected CTAs returned unchanged bytes. Two altered bits in the same codeword lane were detected in two separate slot tests, with no lower PHY error flag and no final LSU readback. See the [modeled ECC guide](guarded-simulator.md#exercise-modeled-secded-correction-and-detection).

## P183: Exercise a matched modeled host-completion failure

The [modeled completion-error option](evidence/b2-wave-16/w16-dxa-modeled-completion-error.json) returns a matched failed host write response while retaining the original inner CTA byte report. All four response positions were verified. Failure in A left both slots live; failure in B retained A's retirement. Neither case exposed final LSU readback. See the [simulator guide](guarded-simulator.md#inject-one-modeled-host-completion-error).

## P182: Exercise a paid modeled payload read failure

The [one-shot modeled read-error option](evidence/b2-wave-16/w16-dxa-modeled-read-error.json) reaches the stock fault path without changing the input bytes. A late slot A failure retained 80 acknowledged bytes per selected CTA while B completed. A still completed successfully in the separate case that failed B's first payload read. Both batches retained their original completion reports and exposed no final LSU readback. An armed but unused beat did not change the ordinary result. See the [simulator fault guide](guarded-simulator.md#inject-one-modeled-payload-read-error).

## P181: Widen the optional stock simulator result window

The [wide guarded simulator profile](evidence/b2-wave-16/w16-dxa-guarded-sim-wide.json) raises the opt-in result limit to 96 bytes per selected CTA while preserving the 36-byte default. In the actual stock model, CTA 0 and CTA 2 each returned all 96 plain bytes and 95 raw-Snappy decoded bytes across 16 accepted modeled LSU row replies in total. The default binary rejected the same wide inputs before model traffic; the wide binary still rejected a stock source-span violation. See the [wide simulator guide](guarded-simulator.md#use-the-opt-in-wide-profile).

## P180: Build standalone simulator payload images

The [payload image builder](evidence/b2-wave-16/w16-dxa-payload-image.json) assembles exact 384-byte simulator inputs from bounded, non-overlapping binary segments. The host tool builds without Verilator. The optional stock-model test read a padded plain image and a raw Snappy stream ending at the window boundary; both selected CTAs returned the expected bytes. See the [simulator guide](guarded-simulator.md#assemble-payload-images).

## P179: Author and read image-to-column tiles

The [image-to-column round trip](evidence/b2-wave-16/w16-dxa-le128-im2col-tool.json) authors no-swizzle rank-five records and verifies the stock modeled tensor mapper.
It passed **295** CLI checks for padding, dilation, signed origins, batch selection, and a full-physical-image span rejection. Both selected CTAs returned the expected bytes.
See the [descriptor authoring guide](guarded-le128-tool.md).

## P178: Author and read ordered plain affine axes

The [ordered affine round trip](evidence/b2-wave-16/w16-dxa-le128-affine-tool.json) authors and runs plain records with up to five dimensions.
The suite passed **258** CLI checks, including real stock rank-three, rank-four, and rank-five readbacks and a full-shape source denial.
See the [descriptor authoring guide](guarded-le128-tool.md).

## P177: Author and read plain rank-two affine tiles

The [two-dimensional affine round trip](evidence/b2-wave-16/w16-dxa-le128-affine2-tool.json) creates plain rank-two records and checks the stock modeled reads.
The CLI suite passed **230** checks across both-selected-CTA readback, mixed ranks, a full-physical-shape span denial, and the rank-one-only compression limit.
See the [descriptor authoring guide](guarded-le128-tool.md).

## P176: Author and model raw DEFLATE streams

The [raw DEFLATE round trip](evidence/b2-wave-16/w16-dxa-le128-deflate-tool.json) creates descriptors with `pack-deflate` and runs caller blocks through the stock modeled decoder.
Its **218** CLI checks covered fixed-Huffman and stored-block readbacks and separate rejection tests for malformed, truncated, zlib-wrapped, and out-of-window inputs.
See the [descriptor authoring guide](guarded-le128-tool.md).

## P175: Author and model raw LZ4 blocks

The [raw LZ4 round trip](evidence/b2-wave-16/w16-dxa-le128-lz4-tool.json) creates descriptors with `pack-lz4` and uses the stock modeled decompressor on caller input.
Its **183** CLI checks covered exact readback, a real LZ4 format error with original `[32,0,32]` committed counts and no LSU readback, a wrong-codec result, and stock source-span rejection.
See the [descriptor authoring guide](guarded-le128-tool.md).

## P174: Author raw Snappy input records

The [LE128 command-line tool](evidence/b2-wave-16/w16-dxa-le128-snappy-tool.json) now writes descriptors for raw Snappy blocks with `pack-snappy`.
An end-to-end proof passed **150** checks using descriptors emitted by the tool. The modeled stock path accepted valid inputs, retained the real partial report for a bad copy offset, and rejected an out-of-window source span.
See the [descriptor authoring guide](guarded-le128-tool.md).

## P173: Raw Snappy through stock modeled DXA

The [opt-in raw Snappy simulator proof](evidence/b2-wave-16/w16-dxa-guarded-snappy.json) passed **408** checks in seven CLI processes.
Modeled CTA readback matched the caller blocks, including after a literal changed. The bad copy offset produced the original failed report with `[4,0,4]` committed counts and no LSU readback.
See the [simulator guide](guarded-simulator.md).

## P172: Author and inspect LE128 DXA records

The [host LE128 descriptor tool](evidence/b2-wave-16/w16-dxa-le128-tool.json) creates and inspects canonical input files without building the simulator.
The real modeled path accepted records authored by the tool and returned the expected 12- and 36-byte results on both selected CTAs. It separately rejected a canonical record whose source span was one byte too long.
See the [descriptor authoring and inspection guide](guarded-le128-tool.md).

## P171: Bounded variable-size guarded DXA readback

The [variable-size guarded DXA simulator](evidence/b2-wave-16/w16-dxa-guarded-sim-sizes.json) supports **1–36 result bytes per selected CTA** with rank-one, uncompressed 8-, 16-, or 32-bit elements.
It reads only the modeled local-memory rows that contain committed bytes. Eight fresh CLI invocations passed **493** checks, and the original seven-invocation CLI suite still passed **275** checks.
See the [simulator build and input guide](guarded-simulator.md).

## P170: File-fed guarded DXA simulator

The [standalone guarded DXA simulator](evidence/b2-wave-16/w16-dxa-guarded-sim.json) passed **275** checks across seven CLI runs, plus **398** separate helper checks.
Changing only the input payload files changed all four readbacks from the modeled LSU in each successful run. A canonical record with an out-of-window span was rejected before device PHY reads or writes, completion writes, or LSU reads.
See the [simulator build and input guide](guarded-simulator.md).

## P169: Detailed guarded transport client

The [opt-in detailed host client](evidence/b2-wave-16/w16-dxa-transport-client.json) passed **89,378** checks across eight modeled runs and **6,498** separate host-only checks.
It preserves the original partial [8,0,8] service result after a modeled payload-read error. In a separate run it retains the clean inner [20,0,20] result when the original completion writer's second B returns SLVERR.
See the [host client guide](../../sw/runtime/include/experimental/DXA_TRANSPORT_CLIENT.md).

## P168: Trusted guarded host transport

The [opt-in trusted host transport](evidence/b2-wave-16/w16-dxa-guarded-transport.json) passed **65,957** checks across eight modeled runs, plus **847** independent writer checks.
Command capture, actual stock transfer, and accepted typed result are separate. The older stock HOST receipt cannot pay ahead of the original unpaid HI B.
See the [transport guide](../../hw/rtl/dxa/v2/B2_GUARDED_HOST_TRANSPORT.md).

## P167: Host-owned guarded batch submission

The [opt-in guarded host batch](evidence/b2-wave-16/w16-dxa-guarded-batch.json) passed **45,830** checks across five actual modeled runs, plus **2,055** separate host-only checks.
The C++17 session drives protected provisioning, checked staging, the stock split doorbell, and exact typed completion summaries. No default backend or device transport changed.
See the [host submission guide](../../sw/runtime/include/experimental/DXA_GUARDED_BATCH.md).

## P166: DXA LE128 host codec

The [opt-in DXA LE128 C++17 codec](evidence/b2-wave-16/w16-dxa-le128.json) passed **7,294** host-only checks and **8,311** separate differential checks against the unchanged stock RTL publisher and fetcher.
The optional package builds and installs independently of the default runtime. It validates record structure, not address authorization or dynamic span admission.
See the [codec guide](../../sw/runtime/include/experimental/DXA_LE128.md).

## P165: Protected banked metadata intake

The [opt-in banked descriptor queue](evidence/b2-wave-16/w16-banked-descriptor-queue.json) passed **27,494** checks through independently paid protected writes and real four-lane modeled metadata reads.
New intake requires all four successful seed-write receipts, the paid read-only configuration, and acceptance of the typed activation report. Neither tested media failure staged a descriptor.
See the [design guide](../../hw/rtl/dxa/v2/B2_BANKED_DESCRIPTOR_QUEUE.md).

## P164: Checked host descriptor intake

The [opt-in checked host descriptor intake](evidence/b2-wave-16/w16-host-descriptor-ingress.json) passed **23,100** checks across seven modeled runs.
It stages only a record validated after its two matching host reads, not on a raw return or doorbell write. Malformed responses and clean invalid records did not stage work.
See the [design guide](../../hw/rtl/dxa/v2/B2_HOST_DESCRIPTOR_INGRESS.md).

## P163: Trusted descriptor queue

The [opt-in trusted descriptor queue](evidence/b2-wave-16/w16-guarded-descriptor-queue.json) passed **24,024** checks through the stock doorbell, guarded descriptor service, and completion writer.
Slot reuse requires two matched successful B responses and acceptance of the separate typed host report. A wrong ID on the second B or an accepted partial high-half tail write did not release either slot.
See the [design guide](../../hw/rtl/dxa/v2/B2_GUARDED_DESCRIPTOR_QUEUE.md).

## W16-A: standalone checkpoint

The default scheduler and SECDED codec passed pinned Verilator 5.050 lint
and assertion-enabled simulation, and slang-enabled Yosys synthesis with
structural checks:

| Target | Passed checks | Scope |
| --- | ---: | --- |
| Pseudo-channel scheduler | 47,258 | Legal command timing, same-bank order, stalled output, refresh and aged-transaction progress in directed and seeded workloads |
| Extended Hamming (72,64) codec | 45,568 | Clean encoding, every single-bit fault and every double-bit pair on 16 test words |

The main scheduler workload accepted 2,155 requests and observed exactly
2,155 matching read/write command handshakes. That is command-sink
accounting, not the count of completed memory data transfers. The
[source-bound evidence](evidence/b2-wave-16/w16-a.json) records the four
reviewed inputs, tool versions and the bounded scope.

From an out-of-tree configured build, run:

```sh
make wave16-a W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

Use the project's pinned Verilator 5.050 and a Yosys installation that
provides the Slang plugin. This named build target creates a new evidence
directory per run and leaves the default legacy GPU build unchanged. It
fails on a failed process, a simulator warning or error, an invalid test
counter record, or an input changing during the run. It doesn't mark the
wave complete. The native controller and DXA/TMA are separate test scopes
from the standalone leaves.

## W16-DE: standalone raw decompression checkpoint

The [byte-stream engine](../../hw/rtl/de/README.md) accepts raw LZ4 blocks,
raw Snappy blocks with a 64 KiB default history, and raw RFC 1951 DEFLATE
(stored, fixed and dynamic blocks). A descriptor gives exact compressed and
expected decoded byte counts. There is no container, checksum, or external
dictionary support. Codec ID 3 is reserved and returns unsupported; this
checkpoint provides no Bitcomp or vendor-format compatibility.

Independent liblz4, libsnappy and zlib reference fixtures drove 221 jobs
(186 expected successes and 35 expected rejections). The C++ scoreboard
compared 947,124 decoded bytes and passed 8,043,766 checks in the
assertion-enabled simulator. A deliberate held-output mutation failed the
named RTL assertion; the original reached and passed the tested stall. The
runner also rejects ambiguous result counters and malformed corpus records.
The [source-bound evidence](evidence/b2-wave-16/w16-de.json) records the
corpus hash, exact inputs and gate scope.

From an out-of-tree configured build, with native liblz4, libsnappy, zlib,
and a C++ compiler available, run:

```sh
make wave16-de W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

The target retains a fresh per-run directory (configurable with `W16_DE_OUT`)
and leaves the default build unchanged. It uses Verilator 5.050 for strict
lint and assertion-enabled simulation. Yosys checks frontend elaboration and
inferred memory structure, not mapped area, timing or a hardware throughput
target. The test is isolated from HBM and 5D DXA/TMA. Decoded bytes can stream
before the final response; a downstream destination must not treat them as
committed on a decode failure.

## W16-NATIVE: full-beat controller with a modeled PHY

[`VX_hbm3e_controller`](../../hw/rtl/hbm3e/VX_hbm3e_controller.sv) composes
the scheduler and SECDED lanes. Its default profile has two independently
scheduled channels, eight banks and eight outstanding slots per channel,
and 512-bit full-beat transfers. The native host address is a 25-bit beat
index, not a byte address; from the least-significant bits it selects
channel, column, bank, then row. The host tag must be unique across both
channels until the host accepts the response. Read and write operations can
complete out of request order; the response echoes the tag and direction.

A request handshake saves the transaction, not its result. Data commands
need one matching return on the same PHY channel before healthy requests
can retire. Row management and refresh commands do not need a data return.
A newly admitted request on a faulted channel instead returns a tagged
error without issuing a new data command. Host and PHY payloads are held
stable under backpressure. A detected uncorrectable read or PHY error
reports an error, zero read data and no correction flag. Each read codeword
uses SECDED, not Chipkill. The controller has no byte-mask or read-modify-write
interface.

The PHY adapter must return each accepted data token once, eventually, on
the original channel. Tokens use a finite generation counter; an arbitrary
late duplicate matching a reused token after wrap is outside the contract.
Reset cancels outstanding requests, and the PHY must flush old returns and
reset command state with the controller. Physical memory ordering and
rollback after writes are not implied by the modeled return sequence.

The default-profile bench passed **16,502 checks**, including **337 tagged
native completions** and **two coordinated-reset cancellations**. Directed
and seeded cases covered independent channel and response stalls, return
timing and reordering, stale-token rejection, refresh fault isolation, and
SECDED correction and failure reporting. Native completions and accepted
column commands are counted separately. See the [source-bound evidence](evidence/b2-wave-16/w16-native.json).

```sh
make wave16-native W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

From a configured out-of-tree build, this target runs pinned Verilator 5.050
with assertions and strict lint, and slang-enabled Yosys generic mapped
synthesis with `check -assert`. A new evidence directory is created per run
under `W16_NATIVE_OUT`. This does not qualify any physical PHY, AXI, P2 fabric
adapter, byte-strobe path, or end-to-end DXA/TMA.

## W16-AXI: reduced AXI4 slave bridge

[`VX_hbm3e_axi`](../../hw/rtl/hbm3e/VX_hbm3e_axi.sv) adapts aligned, unlocked,
full-width INCR bursts to the full-beat native controller. The read and
write directions each allow one active burst and one outstanding native
beat. They can advance independently. Responses preserve the AXI ID,
hold their data/status under backpressure, and identify the last read beat.
A write response waits for accepted write data to drain and the native
beats actually issued to finish. Transfers crossing 4 KiB or exceeding the
native aperture terminate with an AXI error without accessing memory.

All-zero write strobes are no-ops on otherwise valid beats. Nonzero partial
strobes are rejected; there is no byte-mask read-modify-write implementation.
Unsupported burst modes, narrow transactions, lock/exclusives and atomics
are not implemented. Rejected writes still need the declared number of
write-data handshakes; an error does not roll back earlier good beats.

| Verification target | Passed checks | Scope |
| --- | ---: | --- |
| Standalone protocol | 6,453 | Default bridge, modeled native responder |
| Default address geometry | 4,703 | 48-bit AXI byte address, 25-bit native beat address |
| Narrow address geometry | 4,703 | 12-bit AXI byte address, 6-bit native beat address |
| Native composition | 1,841 | Actual bridge/controller/SECDED RTL, two simulated PHY endpoints |

The geometry suites prevent long invalid burst lengths from wrapping to
apparently legal spans. The composition checks real read/write command and
return handshakes through the RTL controller under independent channel
stalls. See the [source-bound evidence](evidence/b2-wave-16/w16-axi.json).

```sh
make wave16-axi W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

Run from an out-of-tree configured build. The target runs all four asserted
simulation cases and generic mapped Yosys synthesis with `check -assert`
of the **standalone default bridge**, not the combined RTL. Each run records
fresh evidence under `W16_AXI_OUT`. This is not full AXI4 conformance,
coherent SoC integration or physical HBM qualification.

## W16-DXA: opt-in tensor endpoint with modeled memory endpoints

The [DXA/TMA v2 RTL endpoint](../../hw/rtl/dxa/v2/README.md) walks 1–5D
descriptors, applies im2col or optional destination swizzling, and multicasts
elements to selected CTA endpoint IDs. Barrier arm precedes memory traffic;
only an identified destination commit advances its byte count. The integrated
bench composes actual controller, SECDED, codec and DXA RTL with modeled PHY
and CTA bank endpoints. It checks unaligned and crossing reads, ECC state,
backpressure, sparse fanout, wrong-endpoint/error commits, and raw LZ4,
Snappy and stored DEFLATE. Snappy's overlap-copy witness crosses an HBM beat
boundary and a CTA row boundary, with independently decoded reference bytes.

| Verification target | Passed checks | Commands |
| --- | ---: | ---: |
| Standalone DXA and codec | 21,568 | 98 |
| Native HBM and DXA/codec with modeled CTA endpoints | 105,809 | 11 |

These simulation profiles use 32-bit source addresses, 4 KiB per CTA local
address space, five modeled CTA endpoints, and a smaller 512-byte DE history.
Yosys maps the default **engine** to generic gates and separately checks the
integrated test top while retaining inferred memories. The latter does not
qualify combined logic mapping, throughput or PPA. See the
[source-bound evidence](evidence/b2-wave-16/w16-dxa.json).

```sh
make wave16-dxa W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

Run from an out-of-tree configured build in a checkout containing the legacy
baseline commit. The test leaves the existing DXA and ISA path unchanged and
retains fresh evidence under `W16_DXA_OUT`. An error may leave partial CTA
writes; a consumer must not use the tile as complete unless terminal status
is successful. The endpoint alone does not isolate temporary bytes, roll
back a failed transfer, or implement the coherent SoC adapter, actual CTA
barrier delivery, Bitcomp or physical PHY support.

## W16-DXA-COMPLETION-RECEIVER: owned retirement

The [receiver design](../../hw/rtl/dxa/v2/COMPLETION_RECEIVER.md) adds an opt-in
single-owner leaf that accepts the engine's real expectation and terminal
interface and emits one held, typed result. It fails closed on malformed
matching events and rejects stale different-tag traffic without replacing the
owner. A matching replay after tag reuse is not distinguishable without a
carried epoch or a separately guaranteed drain. No stock barrier, default ISA
path or physical interface changes. The evidence remains scoped to local
RTL and modeled memory responses.

The direct run passed **1,823 checks** across four real-engine cases and 16
injected receiver cases. The separate depth-32 leaf proof covers symbolic
3-CTA and 1-CTA instances with two-bit tags and three-bit counts. All 12
reachability goals have concrete models, and removing the terminal-tag
check or exposing retirement before the terminal produces a counterexample.
The bounded proof is not an unbounded, default-width, or liveness result.

```sh
make wave16-dxa-completion-receiver W16_VERILATOR=/path/to/verilator
make wave16-dxa-completion-receiver-formal W16_YOSYS=/path/to/yosys     W16_SLANG_PLUGIN=/path/to/slang.so
```

See the [source-bound verification](evidence/b2-wave-16/w16-dxa-completion-receiver.json).

## W16-DXA-CTA-COMPLETION-DISPATCH: local typed delivery

The [dispatcher design](../../hw/rtl/dxa/v2/CTA_COMPLETION_DISPATCH.md)
observes the accepted launch and expectation, then consumes the existing
completion receiver's typed terminal. Each actually armed CTA has an
independent held result. Aggregate completion follows all selected
acknowledgments, and a transfer failure remains a failure even on full
counts. Preflight rejection sends no CTA event. The stock barrier and
default engine remain untouched.

The direct bench passed **2,926 checks** across four real-engine commands
with modeled memory responses and nine injected dispatcher cases. It
exercised both recipient orders, held CTA and aggregate events, preflight
rejection, and partial and zero-byte transfer failures. The independent
bounded leaf proof checks 32 assertions through state 32 on symbolic 3-CTA
and 1-CTA short-width instances. Twelve reachability goals have concrete
witnesses. An early aggregate and incorrectly discarding a stalled peer
both produce counterexamples. This is bounded local evidence, not a proof of
default geometry, global liveness, or a stock barrier.

```sh
make wave16-dxa-cta-completion-dispatch W16_VERILATOR=/path/to/verilator
make wave16-dxa-cta-completion-dispatch-formal W16_YOSYS=/path/to/yosys     W16_SLANG_PLUGIN=/path/to/slang.so W16_SMTBMC=/path/to/yosys-smtbmc     W16_BITWUZLA=/path/to/bitwuzla
```

See the [source-bound verification](evidence/b2-wave-16/w16-dxa-cta-completion-dispatch.json).

## W16-DXA-HBM-CTA-LMEM: combined modeled-PHY transfer

The [combined test](evidence/b2-wave-16/w16-dxa-hbm-cta-lmem.json) connects the
unchanged native HBM guard/controller to the existing CTA bridge and three
stock banked LMEMs. Two commands (direct and raw Snappy) passed **64,093 checks**,
including nine modeled PHY read returns, 18 actual DMA writes/bank strobes/
commits, 56 selected bytes and 770 real LSU readbacks. Two reads while the
first commit was held checked causality. This verifies the scoped composition,
not a stock kernel, consumer barrier, rollback, coherent SoC or physical PHY.

```sh
make wave16-dxa-hbm-cta-lmem W16_VERILATOR=/path/to/verilator
```

## W16-DXA-CTA-LMEM: direct banked destination checkpoint

The [opt-in bridge](../../hw/dv/hbm_de/DXA_V2_CTA_LMEM_BRIDGE.md) binds a
CTA ID directly to its exclusive stock LMEM DMA port. It validates the
full row index, endpoint ID and nonzero byte enables before issuing a
32-byte row. A successful held commit is registered only after that
port's actual write grant; the stock DMA write has no return response.
Rejected rows do not issue a DMA write.

The asserted test passed **75,142 checks**, including one rank-1 command
through the unchanged DXA engine and formatter, a modeled source and three
stock LMEM RTL instances, each with four eight-byte banks. Sparse mask
`101` issued five row writes spanning two rows at each selected endpoint.
Two separate valid raw boundary writes and four rejected raw requests
exercised the adapter directly.
The bench observed 12 DMA writes, 16 bank-write strobes and 1,154 LSU
readbacks, including two while one commit was held. A separately built
control that issued a success on ingress failed the intended check.

```sh
make wave16-dxa-cta-lmem W16_VERILATOR=/path/to/verilator
```

The [source-bound evidence](evidence/b2-wave-16/w16-dxa-cta-lmem.json)
retains the five pinned inherited stock diagnostics from lint and build;
no other warnings are accepted. The control is separate from the named
target. This verifies modeled source traffic and real local-memory RTL,
not a single HBM-to-LMEM pipeline, hardware timing, stock ISA or barrier
wiring, error propagation through the full engine, or rollback.

## W16-GUARD: shared native beat ordering and repair

[`VX_hbm3e_beat_guard`](../../hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv) compares
normalized physical beat numbers across client ports. Requests to the same
beat serialize; requests to other beats can advance. A masked write holds
its reservation across read, merge, and real write completion. A client
scrub reads the beat and rewrites only if corrected; a failed read cannot
trigger either writeback. The published AXI subset still rejects nonzero
partial strobes.

A direction-mismatched reply with the active token is a protocol fault, not
completion. The guard holds the same-beat reservation until a conforming
reply arrives and then reports a tagged error. Coordinated reset instead
cancels the operation and flushes both ends. The guarantee requires all
clients for that physical beat to use the same guard, one truthful completion
per operation, and no bypass. Upstream components must translate poison to an
error when using the native status interface. Finite tokens are not replay
protection across arbitrary wrap; an error does not imply write rollback.

The [guarded native top](../../hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv) wires
the guard to the actual native HBM controller without exposing its private
native port. The bench uses a dual-channel simulated PHY. Standalone and
composition benches passed 8,793 and 2,578 checks. The Yosys SAT run checks
31 steps of a directed small-geometry trace, with symbolic mask/data and
read faults. Four reachability queries produce concrete witnesses and
three temporary RTL mutations produce real counterexamples. This is not a
proof over arbitrary backpressure, reset timing, or corruption. Generic
mapped synthesis and `check -assert` cover the standalone default guard only.
See the [source-bound evidence](evidence/b2-wave-16/w16-guard.json).

```sh
make wave16-guard W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

Run from an out-of-tree configured build with pinned Verilator and
slang-enabled Yosys. The command retains fresh evidence under `W16_GUARD_OUT`.
No background scrub walker, masked AXI extension, P2 coherent adapter, or
physical timing/PHY certification is included.

## W16-SYMBOL-ECC: standalone logical codec

[`VX_hbm3e_symbol_ecc`](../../hw/rtl/hbm3e/VX_hbm3e_symbol_ecc.sv) encodes one
64-byte data beat as two alternating systematic RS(36,32) byte interleaves.
The 576-bit code stores the 64 data bytes first and eight interleaved parity
bytes afterward. The wire width matches the existing SECDED path, but the
format does not; current controller and guard continue using SECDED.

Correction mode can repair one erroneous byte symbol per interleave. When
neither interleave has more than three faults, two or three in either
interleave cause rejection rather than a single-symbol correction.
Detection-only mode detects one through four faults per interleave. A
rejected decode returns an error with neither useful output data nor a
rewrite codeword. These logical conditions do not determine what an actual
memory-device fault does without a tested physical lane map.

The independent polynomial/noise scoreboard passed **2,772,378 checks**,
including 18,360 single-symbol fault cases and 1,296 two-interleave location
pairs. It admitted 22,016 jobs; two were deliberately canceled by reset.
A temporary RTL mutation dropping the fourth syndrome must fail its specific
false-alias negative check. Yosys generic mapped synthesis and structural
checks passed for the leaf only. See the [source-bound evidence](evidence/b2-wave-16/w16-symbol-ecc.json).

```sh
make wave16-symbol-ecc W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

Run from an out-of-tree configured build. Pinned Verilator lint and assertion
tests leave a fresh receipt under `W16_SYMBOL_OUT`. There is no control-pipeline
or controller integration, physical DRAM map, Chipkill qualification, PPA or
silicon implication in this checkpoint.

## W16-CODEWORD-PORT: standalone static ECC format selection

The [tagged codeword port](../../hw/rtl/hbm3e/CODEWORD_PORT.md) accepts one
unretired codec request. Default `ECC_FORMAT=0` selects SECDED. A separate
elaboration with `ECC_FORMAT=1` and 512-bit data selects the logical symbol
codec. Even at equal codeword width these formats are not interchangeable.
The reported storage format is a static identifier, not on-media metadata
or a detector. The owner of a memory region must establish the format before
opening stored data; there is no migration or warm switching here.

| Asserted test configuration | Passed checks | Generic mapped Yosys |
| --- | ---: | --- |
| Default SECDED, 512 bits | 14,031 | Pass |
| Explicit symbol, 512 bits | 7,219 | Pass |
| SECDED, 128 bits | 4,091 | Pass |

The directed scoreboard checks literal codewords, encode and decode behavior,
correction and rejection, and tag/data stability with stalled responses.
Coordinated reset cancels unfinished codec work, not memory writes. Two
small combinational SAT checks prove that a reserved format and symbol
mode with 128-bit data hold request readiness and response validity low
while reporting the reserved storage format (with assertions disabled).
An out-of-tree RTL mutant using an unaccepted request tag fails the
directed association check. See the
[source-bound evidence](evidence/b2-wave-16/w16-codeword-port.json).

```sh
make wave16-codeword-port W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

Run from an out-of-tree configured build with pinned Verilator and
slang-enabled Yosys. The target retains a fresh receipt under
`W16_CODEWORD_PORT_OUT`. The generic map is for the wrapper and selected
published leaf only. Native controller, guard and AXI defaults are unchanged.
There is no controller attachment, PHY, physical Chipkill, or device
qualification in this checkpoint.

## W16-CODEWORD-CHANNEL: opt-in modeled encoded storage

The [single pseudo-channel](../../hw/rtl/hbm3e/CODEWORD_CHANNEL.md) composes the
existing scheduler and tagged codeword port for one full 512-bit host beat
at a time. The external sink owns the 576-bit encoded storage. Default SECDED
and explicit symbol ECC use different, statically provisioned media layouts;
the channel does not detect or convert them. A write succeeds only on the
matching terminal acknowledgment for an accepted data command. A read
decodes the bytes returned by the sink and never implicitly rewrites them.

Two strict assertion-enabled simulations passed **5,528 checks**: 2,480
with default SECDED and 3,048 with the explicit symbol codec. Across the two
separate simulations, the test saw 30 host results, ten write acknowledgments,
eight modeled commits and two coordinated reset cancellations. It verifies
literal media bytes, actual modeled write/readback, delayed and same-edge
acknowledgments, transport and decode errors, output backpressure, and
refresh service and overdue behavior. Two out-of-tree RTL mutations failed
their named early-write and premature-echo checks. Generic mapped synthesis
and structural checks covered this composition separately in both formats.
See the [source-bound evidence](evidence/b2-wave-16/w16-codeword-channel.json).

```sh
make wave16-codeword-channel W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

Run from an out-of-tree configured build. Evidence is retained under
`W16_CODEWORD_CHANNEL_OUT`. The model assumes an exclusive, already
provisioned sink, no stale returns when the 8-bit token can be reused, and
coordinated reset and flush. There is no timeout or memory rollback
guarantee and no wiring into the existing multichannel controller, guard,
AXI or default GPU. This is not a physical PHY, memory-device, Chipkill,
timing or throughput qualification.

## W16-CODEWORD-ARRAY: two opt-in modeled channels

The [two-channel array](../../hw/rtl/hbm3e/CODEWORD_ARRAY.md) routes the low bit
of the 25-bit native beat address to two independent full-beat codeword
channels. Each channel can hold one accepted operation. Its 8-bit media
token is local to that lane. By contrast, a host tag must be unique across
both channels until the host accepts the response; even an idle peer
cannot accept a duplicate live tag. Simultaneous results use rotating
priority, and a stalled result keeps its selection and all response fields
until accepted.

The validation uses separately provisioned modeled stores and actual
encoded write/readback data. It passed **1,336 asserted checks**:
619 with default SECDED and 717 with explicit symbol ECC, one static
format for both lanes in each test. The two runs observed 26 host responses,
four modeled write commits and four coordinated reset cancellations.
It also covers peer progress with a stalled command, same-valued tokens
on separate lanes, tied results, held-response stability, distinct correction/error
status and per-lane refresh. Three live out-of-tree mutations were
rejected for fixed priority, switching a held response and a duplicate
tag admission. The array composition passed generic mapped Yosys synthesis
and structural checks in both configurations. See the
[source-bound evidence](evidence/b2-wave-16/w16-codeword-array.json).

```sh
make wave16-codeword-array W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

The out-of-tree target retains receipts under `W16_CODEWORD_ARRAY_OUT`.
It requires lane-local matching terminal acknowledgments and coordinated
reset/flush; media contents do not reset or roll back. The modeled formats
are not interchangeable, and there is no dynamic detection, media
migration, cross-channel coherence, guard or AXI integration. The
existing native controller and default GPU are unchanged. This is not a
drop-in PHY, physical Chipkill, timing, or throughput qualification.

## W16-CODEWORD-GUARDED: shared beat guard over the modeled array

The [opt-in composition](../../hw/rtl/hbm3e/CODEWORD_GUARDED_TOP.md) wires the
published shared beat guard directly to the two independent codeword lanes.
Ordinary full writes skip the read; masked writes read, merge and re-encode
under one same-beat reservation through the real modeled terminal write
acknowledgment. A failing prerequisite read does not write. A zero mask
is a local no-op. Every requester of that beat must use the same guard.
In the test a younger eligible read could proceed once the write had
committed even while the old client held its response. The tested peer
progress does not remove all head-of-line blocking.

Two asserted simulations passed **2,531 checks**: 1,019 default SECDED
and 1,512 explicit symbol ECC, each with one fixed format on both lanes.
Each run retired eight client operations and observed six modeled reads
and three modeled write commits. The scoreboard checked exact encoded
media and a 16-byte mask across all eight 64-bit groups. It checked
preservation of a repaired unmasked SECDED byte; the symbol test saw
correction during its merge with the affected byte itself masked. Both
generic mapped synthesis jobs passed, and out-of-tree lane-routing and
correction-status mutations failed their named checks.
See the [source-bound evidence](evidence/b2-wave-16/w16-codeword-guarded.json).

```sh
make wave16-codeword-guarded W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

The out-of-tree target retains evidence under `W16_CODEWORD_GUARDED_OUT`.
This verifies the ordinary modeled read, full-write and masked-write
interface only. No maintenance-walker qualification, cross-channel
coherence, native-controller replacement, AXI or DMA binding, real PHY,
hardware rollback, Chipkill or measured timing is implied.

## W16-DXA-CTA-READ-GATE: accepted typed completion to a real stock LSU read

The [opt-in CTA read gate](../../hw/rtl/dxa/v2/CTA_LMEM_READ_GATE.md)
grants a single aligned eight-byte read inside an owned contiguous
destination on a matching, accepted per-CTA success. The accepted
record, not an offered event or aggregate, is the permission. One
selected CTA can complete a real read even while its peer's event is
backpressured. Each read uses the true stock LSU and bank return. An
invalid span, wrong job, reused grant, or typed failure cannot produce
a memory read. A no-arm preflight result cancels on the exact accepted
aggregate without waiting for a per-CTA event that does not exist.

The asserted integration passed **39,163 checks in 2,722 cycles** over
five jobs: direct transfer, fixed raw DEFLATE, a real trailing-byte
failure after the last bank commit, a no-arm preflight failure, and a
clean direct refill. It observed 64 real DMA grants, six gated stock
LSU reads and 47 separate stock LSU fixture reads. In the late case,
both destinations retain their written bytes, but neither failed CTA
gains read permission. The [source-bound receipt](evidence/b2-wave-16/w16-dxa-cta-read-gate.json)
records the named run and three separately built negative controls.

```sh
make -j1 wave16-dxa-cta-read-gate W16_VERILATOR=/path/to/verilator
```

The bound scope is rank-one unswizzled transfers and finite staged
ordering with a modeled PHY and real stock LMEM RTL. It does not verify
an architectural barrier, isolation, a default path, coherent
integration, replay protection, rollback, host visibility, or physical
hardware. Neither wave's status changes.

## W16-DXA-CTA-READ-GATE-FORMAL: bounded ownership and non-vacuity

The [read gate proof](../../hw/rtl/dxa/v2/CTA_LMEM_READ_GATE_FORMAL.md)
exercises the unchanged production leaf with the real LSU interface in
independent one- and three-CTA configurations and a reduced 64-byte
address window. Yosys/Slang and Bitwuzla checked **106 assertions** at
every bounded step 0 through 32 with **10 producer hold assumptions**.
A separate SAT query found a concrete witness for each of nine directed
reachability outcomes without assuming the desired outcome. The
[source-bound receipt](evidence/b2-wave-16/w16-dxa-cta-read-gate-formal.json)
also records separate failures of copied RTL that narrows the address
too soon or ignores the exact raw scalar mask.

The proof checks local ownership, address/debt accounting, backpressure,
typed no-arm cancellation, rejected transfer and malformed echoes, and
release ordering in the reduced model. It does not run the actual codec
or a memory endpoint; the independent integration test exercises real codec
and bank RTL under a modeled PHY.
This does not qualify liveness, all parameter widths, a stock barrier,
exact-tag replay, hardware or uncoordinated reset.

## W16-DXA-CTA-READ-SERVICE: reusable guarded transfer and consumer

The [opt-in production service](../../hw/rtl/dxa/v2/GUARDED_CTA_READ_SERVICE.md)
binds the unchanged guarded DXA transfer and CTA read gate. A common
command acceptance starts both. The service observes actual accepted
CTA and aggregate completions internally, with each consumer's ready
signal independent. The intended integrator connects each indexed DMA
and LSU port to its same exclusively assigned bank instance. A DMA
transfer must acknowledge the actual bank write.

The unchanged C++ scoreboard passed **39,163 checks in 2,722 cycles**
against this newly elaborated production composition and real stock
bank RTL with a modeled PHY. It repeats the earlier directed test
scenarios; matching those results is not exhaustive equivalence. Two
separately built controls exposed accepting a command at only one
child and treating a held completion offer as accepted. The
[source-bound receipt](evidence/b2-wave-16/w16-dxa-cta-read-service.json)
pins the new HDL top and source set separately from the reused C++
class name.

```sh
make -j1 wave16-dxa-cta-read-service W16_VERILATOR=/path/to/verilator
```

This does not alter the stock/default path, authorize parallel access
to the mapped banks, close Wave 16, or establish architectural barrier,
host memory visibility, rollback, or hardware behavior.

## W16-DXA-ZLIB-CTA-SERVICE: guarded zlib bytes to true bank commits

The [opt-in zlib service](../../hw/rtl/dxa/v2/ZLIB_CTA_SERVICE.md) packs
decoded bytes into exact masked rows and sends each row to selected
physical CTA endpoints. Counts advance on genuine bridge commits
backed by real stock ready/valid grants, not output offers.
The independent guarded source terminal controls the integrity status.
No stock command or codec ID is introduced or reinterpreted.

The asserted simulation passed **19,073 checks in 2,006 cycles**.
Two readable members with independently encoded PHY words used
different destination regions. For each, the test withheld the real
Adler-only return until all eight selected bank grants had committed
96 bytes to each selected CTA and the bytes were observed at stock
LSU ports. The good member succeeded. The readable bad Adler member
reported typed failure with the same full real counts. Separate
invalid destination and source-window cases did not arm or grant a
bank write. The
[source-bound receipt](evidence/b2-wave-16/w16-dxa-zlib-cta-service.json)
records the per-case counts and two separate compiled causal controls.

```sh
make -j1 wave16-dxa-zlib-cta-service W16_VERILATOR=/path/to/verilator
```

This directed fixture runs real RTL with a modeled PHY and stored zlib
members. It does not verify a sink write-error response, all zlib
forms, a new stock/default path, rollback, or physical hardware.
Wave 16 stays open.

## W16-DXA-ZLIB-CTA-MEDIA-FAULT: durable prefix and fresh recovery

The [media-error test](../../hw/rtl/dxa/v2/ZLIB_CTA_MEDIA_FAULT.md)
holds the actually accepted mid-frame physical READ. Independent stock
LSU reads verify the earlier committed rows and the untouched incomplete
row before returning a genuine matching media error. The source terminal
reports 64 provisional bytes; typed CTA and aggregate completions keep
the actual 36/0/36 durable counts and error. A fresh queued job completes
without a shared reset and commits a full 96/0/96.

The named asserted model passed **16,596 checks in 1,642 cycles**.
The [source-bound receipt](evidence/b2-wave-16/w16-dxa-zlib-cta-media-fault.json)
records the separate compiled control that substitutes provisional
bytes for committed bytes. The production RTL and test wrapper from
the preceding checkpoint are unchanged.

```sh
make -j1 wave16-dxa-zlib-cta-media-fault W16_VERILATOR=/path/to/verilator
```

This is a modeled matching source read error in one frame shape and a
fresh recovery; it is not a bank-write error, rollback, default path,
arbitrary recovery guarantee or physical qualification.

## W16-DXA-ZLIB-CTA-READ-SERVICE: checked integrity to authorized CTA reads

The [opt-in composition](../../hw/rtl/dxa/v2/ZLIB_CTA_READ_SERVICE.md)
unifies the published zlib CTA writer and typed read gate under a
common real admission edge. The read gate receives only their actual
accepted CTA and aggregate records. Source byte counts, integrity
sideband values and offered results do not authorize a read.

The asserted model passed **26,028 checks in 1,971 cycles**. A genuine
checksum-only READ is held until real bank writes and independent stock
fixture reads show the bytes are present. The readable bad checksum
then cancels both gated reads with zero block-0 offers. A no-arm
source-window failure cancels only on its aggregate acceptance.
A separate good frame permits two actual aligned, tagged stock LSU
reads, including one while the peer CTA event is held. Release waits
for the actual stock result and ownership debt, not an arbitrary delay.
The [source-bound receipt](evidence/b2-wave-16/w16-dxa-zlib-cta-read-service.json)
records separate compiled controls for false CTA success at the gate
and premature preflight cancellation.

```sh
make -j1 wave16-dxa-zlib-cta-read-service W16_VERILATOR=/path/to/verilator
```

This checks only the gated stock-port contract against real bank RTL
and a modeled PHY. Independent fixture reads are visible by design;
there is no global memory isolation, crypto authentication, rollback,
stock barrier, default-path change or physical qualification.

## W16-CODEWORD-RS-SCRUB: directed on-demand repair and clean readback

The [directed repair test](../../hw/rtl/hbm3e/RS_SCRUB_READBACK.md)
uses guard control opcode 2 and the unchanged opt-in codeword top in
explicit RS mode. The modeled media starts with persistent corruption.
The test requires the exact 72-byte repair write and matching successful
modeled acknowledgment before counting the repair. A younger read
returns the original data without correction while the older scrub
result is held. An independent lane completes while the write is held;
clean and uncorrectable scrubs do not rewrite media.

The asserted simulation passed **3,876 checks in 442 cycles**.
The [source-bound receipt](evidence/b2-wave-16/w16-codeword-rs-scrub.json)
records all 23 counters, updates to modeled media, actual commands and
acknowledgments at the modeled PHY interface, and two separately
compiled causal controls. It does not claim visibility into internal
offers hidden by channel backpressure.

```sh
make -j1 wave16-codeword-rs-scrub W16_VERILATOR=/path/to/verilator
```

This is one finite manual repair, not a background scrub walker,
default-path qualification, real device coverage, Chipkill, or
hardware rollback. Wave 16 remains open.

## W16-CODEWORD-RS-SCRUB-RETRY: matching repair write failure and explicit recovery

The new [directed retry test](../../hw/rtl/hbm3e/RS_SCRUB_RETRY.md)
retains the existing codeword guard and observes its true native
boundary passively. A held, matching modeled repair WRITE error retires
as a native error and a typed client failure without correction credit.
The younger same-beat request cannot offer its native read before that
native retirement, even if blocked by the single-channel serializer.
After the error the model still holds the original corrupt codeword,
so the younger read needs correction. A fresh, explicit SCRUB and its
matching successful WRITE acknowledgment store the exact repaired
codeword; the final same-beat read does not need correction.

The asserted simulation passed **3,817 checks in 473 cycles**, with
six native requests and returns and six modeled PHY data commands, a single
write error, and one modeled store. The [source-bound receipt](evidence/b2-wave-16/w16-codeword-rs-scrub-retry.json)
records the skip-error and early-release controls separately. Nothing
here infers physical rollback, a background walker, default-path
operation, generalized device coverage, or hardware timing.

```sh
make -j1 wave16-codeword-rs-scrub-retry W16_VERILATOR=/path/to/verilator
```

## W16-AXI-GUARDED: opt-in byte-masked writes

The [optional AXI wrapper](../../hw/rtl/hbm3e/VX_hbm3e_axi_guarded.sv) extends
the aligned, unlocked, full-width INCR subset with real byte-enable masks.
It captures the mask on the same handshake as the write data, then holds it
under guard backpressure. The shared guard, not the wrapper, orders accesses
to a normalized physical beat and performs the read/merge/write. All clients
of the addressed beat must use that guard, without a bypass. Address-channel
acceptance alone does not order independent AXI read and write channels.

The default AXI bridge remains byte-identical and still rejects nonzero
partial strobes. The optional wrapper keeps zero-mask no-ops and does not
add narrow or unaligned beats, exclusive/atomic commands, transaction-wide
atomicity or hardware rollback after a failure. A simulated write failure
with no model store is not evidence about physical memory commit behavior.

The directed bench passed **158 checks** with actual wrapper, guard, native
controller, scheduler and SECDED RTL plus a simulated dual-channel PHY. It
includes seven guard writes, nine held-mask cycles, eleven B responses, seven
R beats, and one corrected masked write. Two alternate geometries were linted,
not simulated. See the [source-bound evidence](evidence/b2-wave-16/w16-axi-guarded.json).

```sh
make wave16-axi-guarded W16_VERILATOR=/path/to/verilator
```

Run from an out-of-tree configured build with pinned Verilator 5.050. The
target retains lint, asserted simulation and binary fingerprints under
`W16_AXI_GUARDED_OUT`. This is not full AXI4 conformance, P2 or coherent
SoC integration, a physical PHY or a mapped synthesis result for this composition.

## W16-AF4S: project-specific MXFP4 weight storage

[AF4S v1](../../hw/rtl/de/FP4_SPARSE_V1.md) stores already-quantized blocks of
32 E2M1 nibbles and one opaque scale byte. It has raw, sparse bitmap and
positive-zero block modes; all bit patterns are preserved, including the
negative-zero nibble and every scale value. It does not quantize, reorder or
compute with the values. Dense frames may be larger than their input planes;
callers can keep the plain route when AF4S does not save bytes.

The [C++17 API and CLI](../../sw/libs/aigpu_quant/fp4_sparse/README.md) pack
or unpack the separate input planes. Existing outputs are not overwritten,
and aliased output paths reject before either file is created. Separate
files are not a transactional pair if publication encounters an I/O error.
The separate [RTL decoder](../../hw/rtl/de/VX_de_fp4_sparse.sv) validates the
bounded descriptor and grammar, then emits ordered packed weights and scale.
Every output, including the one marked last, is provisional until the
terminal response succeeds. The wire format has no checksum or vendor
interoperability claim.

| Verification target | Observed result |
| --- | --- |
| Standalone RTL | 182,922 checks, 93 jobs (70 successful, 23 expected rejections), three live mutants rejected |
| C++ API and CLI | 4,848 API checks and three byte-exact CLI round-trips, including 1,024 blocks |
| Real CLI output through RTL | 62,580 checks on 1,029 blocks from the three generated frames |

Run from an out-of-tree configured build:

```sh
make wave16-af4s W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

The combined target runs `wave16-af4s-leaf` and `wave16-af4s-producer`, with
fresh receipts under `W16_AF4S_OUT`. `W16_AF4S_CXX` selects the producer compiler.
Pinned Verilator runs the asserted benches, and Yosys checks the standalone
generic-mapped decoder. See the [source-bound evidence](evidence/b2-wave-16/w16-af4s.json).
The raw DE ABI and unsupported codec ID 3 are unchanged. This is not Bitcomp,
an OCP interchange container, the separate FP4 plane adapter, an HBM/DXA/TCU
integration, a model-weight compression benchmark, or physical qualification.

## W16-AF4S-PLANE: opt-in storage into two private planes

The [plane adapter](../../hw/rtl/de/FP4_PLANE_STORE.md) connects the existing
AF4S decoder to separate opt-in weight and scale sinks. Weights use 16
packed bytes per block; scales use one exact byte per block. The adapter
rejects intersecting or out-of-range destination spans before reading the
frame. Each sink provides one ordered terminal result per accepted write.
Input acceptance at a FIFO or switch is not a completed write.

A successful terminal response comes only after exact decode and both
staging planes have completed. The caller still owns publication: keep the
planes private until successful response. A failure can leave partial writes
and returns zero published lengths. This adapter neither rolls back memory
nor automatically publishes a tile. Reset requires both endpoints to flush
pending writes and completions with the adapter.

The asserted standalone bench passed **234,250 checks** across 105 jobs,
including two live mutations rejected for early completion and altered scale
data. With the three actual C++ CLI frames appended, the same RTL bench passed
**337,199 checks** across 108 jobs and compared 3,092 blocks, 1,029 of them
from those frames. The cross-check reconstructs expected bytes from the
original CLI inputs, not from the decoder outputs. See the
[source-bound evidence](evidence/b2-wave-16/w16-af4s-plane.json).

```sh
make wave16-af4s-plane W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

Run from an out-of-tree configured build. The target builds the asserted
RTL and the C++ producer, seals both source sets, checks the standalone
decoder-plus-adapter with generic Yosys mapping, and replays CLI bytes into
modeled private sinks. It retains fresh receipts under `W16_AF4S_PLANE_OUT`.
This is neither an HBM source adapter nor a wired TCU, SoC, or physical
memory datapath. Legacy raw DE and its unsupported selector 3 are unchanged.

## W16-AF4S-NATIVE: opt-in source reads through the guarded HBM model

The [native-source endpoint](../../hw/rtl/de/FP4_NATIVE_STAGE.md) fetches
the exact AF4S byte slices through one client of the shared beat guard, then
sends masked weight and scale writes through two other clients of that same
guard. It rejects overlapping or out-of-aperture spans before issuing memory
requests. Guard responses provide terminal write results: accepting a write
at ingress or issuing a PHY command is not completion.

A late source error cancels the decoder after the input stops, but drains
writes that were already captured. Terminal failure reports zero publishable
lengths and may leave partial data in private storage; the caller must not
publish it. Reset requires coordinated flushing across source, staging and
guarded native work. This alone does not make the raw scale bytes suitable
for the existing TCU metadata layout, or guarantee visibility to a cached reader.

The exact directed bench passed **2,727 checks** (3 successful and 8 expected
non-successes) through the actual guard, controller, scheduler and SECDED RTL
with a simulated dual-channel PHY. It rebuilt and used two actual CLI frame
fixtures, checked staged and neighboring sentinel bytes, observed a corrected
source read, delayed terminal acknowledgments and tested source-failure
drain. Temporary mutations of the staged data and the abort/drain behavior
failed their specified checks. See the [source-bound evidence](evidence/b2-wave-16/w16-af4s-native.json).

```sh
make wave16-af4s-native W16_VERILATOR=/path/to/verilator W16_YOSYS=/path/to/yosys
```

The configured target creates fresh evidence under `W16_AF4S_NATIVE_OUT` and
maps the loader hardware with generic Yosys, not the complete HBM composition.
This is not an ISA or coherent SoC integration, a TCU data path, physical HBM,
performance measurement, or Bitcomp.

## W16-MXFP4-B-LAYOUT: CPU-only stock metadata comparison

The [opt-in host helper](../../sw/libs/aigpu_quant/fp4_sparse/tcu_layout/README.md)
puts the opaque AF4S B scale bytes into the existing MXFP4 metadata layout
for `aigpu-b2-tile` TFR, eight threads, and MXFP4 input / FP32 output.
It leaves the packed B weights untouched. The supported B shape has columns
divisible by eight, logical K divisible by 32, and at most 1,024 AF4S blocks.
The separate B metadata buffer follows stock column-tile and K-tile order:
eight scale bytes followed by 24 bytes of zero padding per tile. Raw AF4S
scale bytes by themselves are not the stock metadata buffer.

The standalone C++ test builds and calls the actual **stock host packer**
using generated tile-profile headers. It discards the stock runtime entry
point and links no device runtime. Tests compared **364,928 words in 646 cases**
and all 128 bytes of an independent `M=16, N=16, K=64` fixture, checked 1,024
weight nibbles, and rejected 11 invalid inputs. See the
[source-bound evidence](evidence/b2-wave-16/w16-mxfp4-b-layout.json).

```sh
make wave16-mxfp4-b-layout
```

Run from an out-of-tree configured build. The target uses a host C++17
compiler (`W16_AF4S_CXX` if needed), generates a separate profile build inside
its fresh evidence directory and leaves the ordinary kernel unchanged.
This is **CPU layout evidence only**. There is no simulated or actual
kernel launch, arithmetic comparison, DMA or cache visibility, or TCU/SoC
attachment. Stock TFR execution remains a separate test milestone.

## W16-AF4S-B-PUBLISH: modeled B and metadata publication

The [opt-in publisher](../../hw/rtl/de/FP4_B_PUBLISH.md) consumes one AF4S B
frame for **N=16, logical K=64**. It uses the existing native loader and
waits for both private planes' terminal write acknowledgments. It then
reads the 32 opaque raw scales and writes four 32-byte metadata tiles,
with eight scale bytes and 24 bytes of zero padding per tile. Only after
all metadata writes are acknowledged may a requester acquire the
versioned descriptor for 512 packed weight bytes and 128 metadata bytes.
The raw scale buffer remains private.

The asserted model passed **12,348 checks** across 16 commands, including
two exact publications and 14 nonpublication outcomes. It used the real
C++ producer and existing metadata helper, an independent byte predicate,
and compared 1,344 model bytes across the two successes, including private
scales. The bench held plane and final metadata acknowledgments, checked
failed or contradictory terminal results and rejected the live mutation
that published at final write ingress. See the
[source-bound evidence](evidence/b2-wave-16/w16-af4s-b-publish.json).

```sh
make wave16-af4s-b-publish W16_VERILATOR=/path/to/verilator
```

The out-of-tree target retains fresh receipts under `W16_AF4S_B_PUBLISH_OUT`.
The functional bench uses modeled guarded-client ports. The published
five-client guard is linted separately and is not instantiated in the
functional model. There is no mapped synthesis, stock kernel/TCU runtime
attachment, cache/coherence or PHY claim. A canceled or failed job can
leave private data; no rollback or allocation guarantee is implied.

## W16-AF4S-B-PUBLISH-GUARDED: test-only composition with the native guard

This [separate integration test](evidence/b2-wave-16/w16-af4s-b-publish-guarded.json)
connects all five publisher clients to the unchanged guarded native HBM
RTL, including scheduler, controller and SECDED, with two modeled PHY
lanes. It uses the same fixed B shape, **N=16, logical K=64**, real C++
producer and host metadata helper. The bench checks independently
expected data and encoded beats, including unselected bytes, neighbors
and both metadata halves when they share a beat.

The asserted simulation passed **16,167 checks** in two jobs. One job
returned the exact descriptor, with 512 packed weight bytes, 32 private
raw scale bytes and 128 external metadata bytes independently checked.
The other returned a failure, not a descriptor, after a matching modeled
error on the final metadata write. The test stalled each final metadata
response and both final private-plane responses, with the plane responses
returning in opposite orders across the two jobs. It checked that no
descriptor appeared before a successful terminal response and that a held
host result blocked the next command. Earlier writes can remain after an
error; this is not rollback.

```sh
make wave16-af4s-b-publish-guarded W16_VERILATOR=/path/to/verilator
```

The out-of-tree target uses pinned Verilator 5.050 for strict lint and
one assertion-enabled no-PCH build. The run logs are retained in
`W16_AF4S_B_PUBLISH_GUARDED_OUT`. There is no new production RTL or default
binding, generic mapping result, stock TFR kernel or TCU run, coherent
SoC, device visibility, physical PHY, or Bitcomp claim.

## W16-AF4S-B-PUBLISH-MULTISHAPE: optional metadata shapes

The [multi-shape design](../../hw/rtl/de/FP4_B_PUBLISH_MULTISHAPE.md) keeps
the fixed profile as the default. In opt-in mode it validates geometry and
private byte spans before traffic, gathers only loaded scales, and publishes
the descriptor only after the terminal metadata acknowledgment.

The modeled guard-client test passed **65,045 checks**: two published jobs and
12 rejected jobs. It exercised all 128 seven-bit tags for the largest job,
then reused scratch for a smaller job without reset. It checked 24,024 bytes,
including private raw scales, and independently checked publication fences.
Both unchanged default regression transcripts matched the earlier sealed logs
byte for byte (12,348 checks at the client model and 16,167 through the actual
guard and modeled PHY).

```sh
make wave16-af4s-b-publish-multishape W16_VERILATOR=/path/to/verilator
```

The [evidence](evidence/b2-wave-16/w16-af4s-b-publish-multishape.json) keeps
the earlier modeled-client and fixed-default scopes separate. The later
[guarded multi-shape test](evidence/b2-wave-16/w16-af4s-b-publish-multishape-guarded.json)
passed **46,447 checks** on one positive opt-in N24/K160 job through unchanged
real guard, scheduler, controller and SECDED RTL connected to dual modeled PHY.
It verified 448 matching guard terminals, 703 modeled PHY returns, 2,520 exact
plane bytes, two held plane fences and the held metadata acknowledgment.
The fixed-shape default remains unchanged. This is not maximum-shape coverage
through the guard, an injected-fault proof, stock kernel, or physical PHY.

```sh
make wave16-af4s-b-publish-multishape-guarded W16_VERILATOR=/path/to/verilator
```

## W16-AF4S-B-TILE-READER: owned read-side integration

The [reader design](../../hw/rtl/de/FP4_B_TILE_READER.md) binds tile geometry
to an actual accepted publisher command and owns one immutable layout-v1
lease until idle release. It uses a dedicated read-only guard client and
exposes only complete tiles. It does not replace the default accelerator path.

The integration test passed **51,378 checks** across 13 tile commands. Two
valid N24/K160 tiles traversed the actual native guard, a modeled dual PHY, and
real compact TCU prefetch (M1/N8/K4), with exact weight and opaque scales at
prefetch output. The test checked 36 matched reader returns, zero reader writes,
one corrected read, nine zero-traffic preflight failures, and suppression
after both a matching final read error and an ECC-valid bad padding byte.
The column-stride mutation is rejected by the independent address oracle.

```sh
make wave16-af4s-b-tile-reader W16_VERILATOR=/path/to/verilator
```

See the [source-bound receipt](evidence/b2-wave-16/w16-af4s-b-tile-reader.json).
This does not qualify arithmetic, stock kernels, general rollback, replay
recovery, coherence, or physical memory.

## W16-MXFP4-OPERAND-GROUPS: compact prefetch to eight-lane arithmetic

The [grouper design](../../hw/rtl/tcu/v2/MXFP4_OPERAND_GROUPS.md) holds the
selected K32 block and its original tags/scales and supplies four separate
eight-lane raw-nibble groups. It does not perform arithmetic or change a
default precision mode.

The real compact prefetch and unchanged eight-lane FEDP composition passed
**336 checks**: three tiles, 192 raw operand bytes, and twelve independently
checked FP32 results (eight finite, four canonical quiet NaN). The bench
checks stalls at raw and result boundaries, exact scale and identity pairing,
and no refill on the final group edge. RNE, C=+0, and accumulation disabled
keep these results separate; this is neither a fused K32 dot product nor a
single HBM-to-arithmetic trace. Separate wrong-stride and wrong-scale source
mutations compile and fail their own checks.

```sh
make wave16-mxfp4-operand-groups W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](evidence/b2-wave-16/w16-mxfp4-operand-groups.json)
records 342 exact inherited arithmetic warning headers in each lint/translation
phase and pins all seven unchanged files. Unexpected, missing, or changed
warnings fail, and compile/simulation diagnostics are still rejected. This is
not a warning-free composition, stock kernel, full-format certification,
or physical qualification.

## W16-MXFP4-SERIAL-ACCUM: sequential FP32 feedback

The [serial accumulator](../../hw/rtl/tcu/v2/MXFP4_SERIAL_ACCUM.md) consumes
one packed tile and one FP32 seed, uses the unchanged grouper and real
eight-lane FEDP, and waits for each rounded return before issuing the next
group. It exposes no output before the fourth return. It holds a tagged
result and cumulative arithmetic flags under backpressure.

The configured gate passed **1,006 checks in 112 cycles** on four compact
prefetch tiles, all 16 real group issues/returns, 16 C dependencies and
256 raw lane bytes. Fixed expected FP32 words and ExactWideAcc agree
with the arithmetic. The 2^24 seed with four +1 groups demonstrates
round-to-nearest ties-to-even that is observably different from a fused
K32 result. A signaling NaN tests sticky invalid; a reserved scale tests
canonical quiet NaN. The two separately compiled controls detect dropped
intermediate C and lost sticky flags.

```sh
make wave16-mxfp4-serial-accum W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](evidence/b2-wave-16/w16-mxfp4-serial-accum.json) records the exact 342 inherited
arithmetic warning headers in each lint and translation phase, with the
seven unchanged source files pinned. Compile and simulation reject fresh
diagnostics. This tests the prefetch-to-arithmetic handoff only. It does
not qualify mid-transaction reset, a fused K32 dot, an AF4S HBM-to-arithmetic
trace, default/stock-kernel integration, or a physical device.

## W16-AF4S-MXFP4-TILE-EXECUTE: modeled memory to arithmetic

The [one-owner bridge](../../hw/rtl/tcu/v2/AF4S_MXFP4_TILE_EXECUTE.md)
captures A, C and identity on the actual leased reader command. Only a
matching clean B read can push the unchanged compact prefetch, which feeds
the unchanged serial accumulator. There is no second B queue. Reader
status and correction are distinct from FP32 flags.

The focused simulator passed **75,188 checks in 8,623 cycles**. The publisher
had 703 actual modeled PHY returns. Baseline positive and negative cases
produced 36 reader reads/returns; the separately injected wrong echo and
retained genuine debt added nine. Exactly two successful tiles reached
prefetch and eight FEDP issue/result pairs. The selected corrected finite
B tile and reserved-scale quiet-NaN tile matched exact FP32 words and raw
lanes. Geometry, matched read error, valid-ECC bad padding and the injected
poison all stayed out of arithmetic. Terminal and lease release backpressure
were checked. Two compiled controls rejected C leakage and a poison bypass.

```sh
make wave16-af4s-mxfp4-tile-execute W16_VERILATOR=/path/to/verilator
```

The [receipt](evidence/b2-wave-16/w16-af4s-mxfp4-tile-execute.json) pins all named-gate sources and the 342 exact
inherited arithmetic warning headers per lint/translation phase. A and C
are explicit fixtures, and the PHY is modeled; there is no stock-kernel,
fused K32, replay, physical or hosted-governance claim.

## W16-AF4S-MXFP4-K-TILE-REDUCE: one column across K32 blocks

The [reducer](../../hw/rtl/tcu/v2/AF4S_MXFP4_K_TILE_REDUCE.md) holds the
true lease through terminal consumption and pulls one independently
tagged A tile only after the prior accepted child result. It uses a single
unchanged tile-execute bridge and stores the rounded FP32 result for
the next K block; it adds no A/B tile buffer.

The focused simulation passed **100,482 checks in 8,710 cycles**.
The 1,382-byte host-generated publication exercised 45 actual modeled
reader transfers and 16 FEDP issue/return pairs across two real runs.
The three-tile success returns FP32 -8 with sticky inexact (a hypothetical
single rounding would be -4). A genuine K2 modeled PHY error credits only
K1 and never offers K3. Overflow, A-source failure, and early/foreign A
echo tests do not start arithmetic. Correction and FP flags remain separate.

```sh
make wave16-af4s-mxfp4-k-tile-reduce W16_VERILATOR=/path/to/verilator
```

The [receipt](evidence/b2-wave-16/w16-af4s-mxfp4-k-tile-reduce.json) pins all sources, the 342 exact inherited arithmetic
warning headers in each lint/translation phase, and two compiled negative
controls. This is a controlled single-column pre-silicon model, not an
eight-column scheduler, stock execution, replay recovery, or physical
qualification.

## W16-AF4S-MXFP4-MASKED-TILE-EXECUTE: one B tile across selected columns

The [masked owner](../../hw/rtl/tcu/v2/AF4S_MXFP4_MASKED_TILE_EXECUTE.md)
feeds one matching B reply to the unchanged prefetch and holds that
entry until the last selected serial issue. One unchanged serial
accumulator returns the columns in order; the public vector is held
until accepted. It has per-column FP32 and flags and a separate tile
correction indication.

The focused simulator passed **107,286 checks in 9,852 cycles**. One
full-mask command used 9 actual modeled reader transfers. The same
eight columns submitted to the same model as eight one-hot requests
used 72. All 32 intermediate FEDP results/flags and all eight final
columns agree. The sparse mask used 9 transfers and 16 group results,
including a selected corrected B lane. The matched final-read error
used 9 transfers and no arithmetic; zero mask made no reader request.

```sh
make wave16-af4s-mxfp4-masked-tile-execute W16_VERILATOR=/path/to/verilator
```

The [source-bound receipt](evidence/b2-wave-16/w16-af4s-mxfp4-masked-tile-execute.json) pins sources and the exact inherited
342 arithmetic warning headers in both lint and translation. A and C
are fixtures, the PHY is modeled, and the counts are not hardware latency
or bandwidth measurements. No stock or default binding is changed.

## W16-AF4S-MXFP4-K-TILE-REDUCE-GUARDED-A: real tagged A reads

The [A source](../../hw/rtl/tcu/v2/AF4S_MXFP4_GUARDED_A_SOURCE.md)
reads one guarded beat for an authorized A record and selects a checked,
aligned half. The unchanged B publisher/reader use guard clients 0–5;
the A source uses the seventh, client 6, read-only. The existing scalar K
reducer consumes the real echoed result, not a fixture-generating responder.

The focused simulation passed **117,490 checks in 8,621 cycles**. Six
accepted A reads and responses [3,3] joined the 36 B reader responses [17,19]
across three executions. A true K2 A-memory error returns a one-tile prefix
and cannot issue K2 B or K3 A. A separate valid-ECC padding error never
reaches B arithmetic. The three-tile retry returns the same exact FP32
trajectory, with a corrected A event and no B correction. Across the suite
all 16 actual FEDP pairs and 256 raw operand bytes are checked.

```sh
make wave16-af4s-mxfp4-k-tile-reduce-guarded-a W16_VERILATOR=/path/to/verilator
```

The [receipt](evidence/b2-wave-16/w16-af4s-mxfp4-k-tile-reduce-guarded-a.json) pins all inputs, the 342 inherited arithmetic headers
in each lint/translation phase, and two causal compiled controls. Standalone
A-leaf generic synthesis reports no structural errors; there is no claim
about full system synthesis, physical timing or stock/device integration.

## W16-AF4S-MXFP4-GUARDED-MASK-K-REDUCE: masked vectors across K32

The [vector owner](../../hw/rtl/tcu/v2/AF4S_MXFP4_GUARDED_MASK_K_REDUCE.md)
uses the unchanged guarded A reader and masked B executor. It updates the
selected FP32 bank and flags only at the accepted complete K vector, holds
the final vector until accepted, and never offers a later A tile after a
failed K.

The actual simulation passed **150,297 checks in 10,904 cycles**.
The three-column grouped run used 3 A and 27 B modeled reads versus
9 A and 81 B in three one-hot runs, with all 36 FEDP group results and
the three terminal columns matching. A matched K2 A fault and a separate
matched final K2 B fault each report one completed K tile and no K3.
The A fault also prevents K2 B. The two compiled controls reject stale
per-column C and requesting K3 after a genuine A failure.

```sh
make wave16-af4s-mxfp4-guarded-mask-k-reduce W16_VERILATOR=/path/to/verilator
```

The [receipt](evidence/b2-wave-16/w16-af4s-mxfp4-guarded-mask-k-reduce.json) binds the exact sources and 342 inherited
arithmetic warning headers for each lint and translation phase. The PHY
is modeled, and the comparison does not certify other masks, hardware
performance, a fused dot, or stock execution.

## W16-AF4S-MXFP4-GUARDED-RESULT-STORE: selected FP32 writeback

The [leased store](../../hw/rtl/tcu/v2/AF4S_MXFP4_GUARDED_RESULT_STORE.md)
uses the actual held vector and the existing guard's partial-write path.
It stores only selected 32-bit words inside a captured writable window.
The vector launch and terminal remain part of the ownership contract.

The actual modeled test passed **181,808 checks in 10,802 cycles**.
It exercises an upstream A failure, a destination excluded by the lease,
a failed read-before-write, a failed final write, and a successful delayed
write acknowledgment. Actual write payloads are checked against a full
independently merged and encoded beat; the unchanged bytes are verified
in that payload, not via a subsequent readback.

```sh
make wave16-af4s-mxfp4-guarded-result-store W16_VERILATOR=/path/to/verilator
```

The [receipt](evidence/b2-wave-16/w16-af4s-mxfp4-guarded-result-store.json) binds exact inputs and the two adversarial controls.
These results do not claim device timing, rollback, or stock DMA support.

## W16-AF4S-MXFP4-GUARDED-RESULT-AXI-READBACK: independent consumer

The [readback test](../../hw/rtl/tcu/v2/AF4S_MXFP4_GUARDED_RESULT_AXI_READBACK.md)
uses client 8 of the same modeled guard to read a real compute-produced
FP32 beat. It verifies the overlap during the p7 write, another read
after the true store receipt and lease release, and a separate read
error. It is not a change to production modules or the stock SoC.

The [receipt](evidence/b2-wave-16/w16-af4s-mxfp4-guarded-result-axi-readback.json) records **152,305 checks in 8,661 cycles**
and binds the exact sources and compiled controls.

## W16-DXA-GUARDED-CTA-SERVICE: owned delivery to banked LMEM

The [service](../../hw/rtl/dxa/v2/GUARDED_CTA_SERVICE.md) binds one guarded
read owner to the banked CTA DMA ports and each typed terminal. The actual
modeled test passed **64,732 checks in 5,047 cycles**: rank-five sparse
multicast, raw Snappy, a genuine modeled read fault, and a real out-of-range
row rejection before physical DMA. The separate synthetic wrong-echo
mode ran **1,341 checks** and still required the genuine read.

The [receipt](evidence/b2-wave-16/w16-dxa-guarded-cta-service.json) binds the native model, retained data and the
negative controls. This does not qualify stock barriers, cache coherence,
a physical PHY, or rollback of accepted partial writes.

## W16-AXI-CODEWORD: static-format guarded memory

The [opt-in top](../../hw/rtl/hbm3e/AXI_CODEWORD_TOP.md) binds one
exclusive guarded AXI client to the modeled two-lane codeword backend.
It admits requests only after a matching declaration of the static
format. The [receipt](evidence/b2-wave-16/w16-axi-codeword.json) records **3,622 SECDED checks**
and **7,290 logical-symbol checks** for matched reads, masked
writes, differential faults, and the held real completion path. The
results do not cover a coherent or physical memory deployment.

## W16-DE-ZLIB: checksummed framing for raw DEFLATE

The [opt-in envelope](../../hw/rtl/de/ZLIB_ENVELOPE.md) qualifies one
dictionary-free 32 KiB zlib member with independent libz checks and
normal raw error propagation. It does not replace the raw ABI or
support gzip, Bitcomp, concatenated members or stock runtime routing.

The [receipt](evidence/b2-wave-16/w16-de-zlib.json) records **123,390 checks in 16,602 cycles**,
including driven ready/valid stalls between the testbench and RTL.
This is not hardware timing or a full mapped netlist.

## W16-DE-ZLIB-GUARDED-SOURCE: checksummed frames from guarded memory

The [source adapter](../../hw/rtl/de/ZLIB_GUARDED_SOURCE.md) binds one
owned READ client and a bounded physical window to the existing byte
reader, feeder, and zlib wrapper. The [receipt](evidence/b2-wave-16/w16-de-zlib-guarded-source.json) records
**29,231 checks in 2,123 cycles**. Real modeled source error,
checksum failure, and malformed header are separate cases. Held output
is honored before private decoder reset, and successful subsequent
reuse does not reset the shared guard or assert rollback.

## W16-DXA-DEFLATE-HUFFMAN: real banked data and final size

The [directed test](../../hw/rtl/dxa/v2/GUARDED_CTA_DEFLATE_HUFFMAN.md)
adds fixed and dynamic raw mode-2 streams through the previously
released guarded DXA path. The [receipt](evidence/b2-wave-16/w16-dxa-deflate-huffman.json) records **46,398
checks in 4,546 cycles**. One correctly decoded payload is
followed by a successful extra physical read. It causes the raw
size failure and typed CTA failure even after every required banked
write has committed. This checkpoint is verification only.

## W16-DXA-ZLIB-CTA-HUFFMAN: full commits do not authorize an invalid wrapped frame

The [directed test](../../hw/rtl/dxa/v2/ZLIB_CTA_HUFFMAN.md) runs unchanged opt-in zlib and CTA
read RTL, real stock banks and a modeled PHY. The [receipt](evidence/b2-wave-16/w16-dxa-zlib-cta-huffman.json)
records **42,107 checks in 3,253 cycles**. It holds the true media
response carrying one extra whole raw byte until all four writes and
independent stock-bank readbacks finish. The unchanged, correct Adler
trailer cannot rescue that frame: the typed transfer still fails with
nested raw size error, and no request reaches the gated stock LSU.
Valid fixed and warm-recovery dynamic members authorize four actual
gated reads across the two selected CTAs. This adds verification only;
it does not change stock routing or make the written memory private.

## W16-DE-ZLIB-GUARDED-RECORD-COMMIT: one validated record per acknowledged write

The [opt-in writer](../../hw/rtl/de/ZLIB_GUARDED_RECORD_COMMIT.md) retains one 64-byte zlib
record privately until a matching successful source terminal arrives.
The [receipt](evidence/b2-wave-16/w16-de-zlib-guarded-record-commit.json) records **8,281 checks in 1,457 cycles**:
three bad destinations reach neither client; a readable bad Adler
leaves its sentinel and never offers a destination write; the healthy
write waits for the real guarded acknowledgment and is read back
independently. A separately matched modeled media write error gets
no success credit and carries no rollback guarantee. This does not
change default or coherent routing, or make a physical claim.

## W16-HBM3E-AXI-SCALAR: aligned eight-byte operations on the existing guard

The [opt-in scalar bridge](../../hw/rtl/hbm3e/AXI_SCALAR_GUARDED.md) uses size-3 AXI
transactions on the 512-bit data bus without changing the full-beat
adapter. The [receipt](evidence/b2-wave-16/w16-hbm3e-axi-scalar.json) records **1,634 checks in 261 cycles**:
a real partial write changes only four bytes and its masked readback
preserves the original bus lane; an address with the same low bits
above the aperture reaches no media. One locally rejected write
continues to drain after early WLAST, and a separate rejected read
returns exactly its three error beats. Two matched modeled media
errors remain errors. This does not establish general AXI compliance,
coherence, physical timing, or rollback.

## W16-DE-MXFP4-ZLIB-A-IMPORT: consume a verified physical record

The [opt-in owner](../../hw/rtl/de/MXFP4_ZLIB_A_IMPORT.md) authorizes the existing MXFP4
publisher/reader/reducer launch only after a true 64-byte write
acknowledgment. The [receipt](evidence/b2-wave-16/w16-de-mxfp4-zlib-a-import.json) records **42,393 checks in
4,171 cycles**: real guard port 6 reads two native A rows from the
same backing updated by port 8, with 18 separate B reads, 24 actual
arithmetic groups and three exact output columns. A live prep success
describes the acknowledged write and joined launch, not the arithmetic
result. Separate overlap, checksum, and failed WRITE cases do not
launch. No stock/default, coherent, rollback, or physical claim.

## W16-DE-MXFP4-ZLIB-A4-COMMIT: two matching acknowledgments before K128

The [opt-in four-row publisher](../../hw/rtl/de/MXFP4_ZLIB_A4_COMMIT.md) checks all 128
decoded bytes and each native padding tail before it offers either
full guard write. The [receipt](evidence/b2-wave-16/w16-de-mxfp4-zlib-a4-commit.json) records **82,097 checks in
7,640 cycles**, four real A-record reads from the acknowledged encoded
backing, 36 B reads, 16 real arithmetic groups, and one exact finite
output. A true matched upper write failure produces a 64-byte
acknowledged prefix, not a usable operand or a rollback guarantee.
A readable normal-checksum frame with a last-row padding error issues
no write. The wider allocation keeper is in DV, not the A publisher,
and there is no stock/default or physical claim.

## W16-MXFP4-GUARDED-C-FEEDBACK: re-use the first real stored result

The [opt-in owner](../../hw/rtl/tcu/v2/MXFP4_C_FEEDBACK.md) admits two exact selected
reductions only through their true result-store and feedback
handshakes. The [receipt](evidence/b2-wave-16/w16-mxfp4-guarded-c-feedback.json) records **29,611 checks in
3,395 cycles** through one shared guard and modeled PHY. The
second pass receives C from the actual first store's backing,
not a host-supplied result. Its subset write preserves the first
pass's other selected word and all sentinels. A rejected mask,
a matched first-store error, and a matched C-read error never
start the second pass. No stock/default, coherent, rollback, or
physical claim is made.

## W16-HBM3E-GUARD-OWNER-HANDOFF: drain one explicit sharing boundary

The [opt-in owner mux](../../hw/rtl/hbm3e/GUARDED_OWNER_HANDOFF.md) keeps a captured WRITE
and its response with the original requester. The [receipt](evidence/b2-wave-16/w16-hbm3e-guard-owner-handoff.json)
records **3,672 checks in 244 cycles**, two actual handoffs, and a
same-tag/same-beat read after the first handoff. Both acceptance of
the original mux response and acceptance of the held switch result
are required; neither the physical completion nor an outer AXI B
response alone serves as a switch. An unrelated guard client
continues, and the reverse switch drains a real matched write error.
This is not a global drain, device result, or stock routing change.

## W16-HBM3E-GUARDED-WINDOW: trusted per-client address and permission grants

The [opt-in window port](../../hw/rtl/hbm3e/GUARDED_WINDOW_PORT.md) starts closed and authorizes
the entire naturally aligned 64-byte guard beat. The [receipt](evidence/b2-wave-16/w16-hbm3e-guarded-window.json)
records **5,160 checks in 268 cycles**. The fixture exercises adjacent
read/write and read-only grants, exact end exclusion, actual masked
write/readback, an independent peer, and the highest legal physical
beat below the exclusive aperture. Accepted typed configuration
receipts commit grants or revoke them on invalid bounds. A pending
configuration waits for the prior native result to be accepted;
the separate AXI B need not be accepted. Stock routing, the wider
coherence boundary and platform qualification remain unchanged.

## W16-DXA-GUARDED-DESCRIPTOR: bounded metadata before transfer

The [opt-in producer](../../hw/rtl/dxa/v2/GUARDED_DESCRIPTOR_FETCH.md) reads two guarded metadata
beats, verifies the version and independently trusted full physical
tensor and destination windows, then offers the unchanged CTA service
a stable command. The [local receipt](evidence/b2-wave-16/w16-dxa-guarded-descriptor.json) records **64,808 checks
in 4,977 cycles**: an actual upper PHY return, error drain, three other
failure conditions, sparse rank-5 transfer, rank-1 reuse, and exact
stock-path data and sentinel checks. No default routing or architectural
barrier is changed; a fetch receipt does not stand in for a child
aggregate or establish an atomic descriptor snapshot.

## W16-DXA-GUARDED-DESCRIPTOR-PUBLISH: write before fetch

The [typed publisher](../../hw/rtl/dxa/v2/GUARDED_DESCRIPTOR_PUBLISH.md) snapshots a canonical record,
writes two complete HBM beats with matched acknowledgments, and
hands their owned slot off to the unchanged guarded fetcher.
The [receipt](evidence/b2-wave-16/w16-dxa-guarded-descriptor-publish.json) records **68,398 checks in 4,982 cycles**
with actual modeled write/readback identity, a real upper-write
failure, downstream span rejection after both writes, a local
metadata/payload overlap rejection and signed-origin OOB fill.
The metadata lease is distinct from the separate CTA payload
and endpoint lifetime. Stock routing and Wave 16 status are unchanged.

## W16-HBM3E-GUARDED-SCRUB-PORT: one authorized foreground repair

The [opt-in permit port](../../hw/rtl/hbm3e/GUARDED_SCRUB_PORT.md) sends only one owned scrub
when a caller supplies a valid exact-beat permit. The [receipt](evidence/b2-wave-16/w16-hbm3e-guarded-scrub-port.json)
records **2,265 checks in 192 cycles**. It distinguishes the real
native repair acknowledgment, same-beat AXI progress after that
acknowledgment, and the later release of the shared scrub slot
at caller receipt acceptance. A different-beat AXI peer also makes
progress while the actual repair acknowledgment waits. Neither
background scheduling nor default stock/coherent integration changes.

## W16-HBM3E-GUARDED-SCRUB-PATROL: bounded explicit repair patrol

The [opt-in patrol](../../hw/rtl/hbm3e/GUARDED_SCRUB_PATROL.md) uses the unchanged single-use
permit port for each real scrub command. The [receipt](evidence/b2-wave-16/w16-hbm3e-guarded-scrub-patrol.json)
records **2,239 checks in 270 cycles**. It distinguishes pause,
foreground yield, quiet pacing and stop from real owed native
completion. Exact deadline equality triggers revocation of an
unused armed permit. Separate attempt and invalid-scope terminations and an
uncorrectable media result after a clean prefix are modeled.
No periodic default policy or stock/coherent integration changes.

## W16-HBM3E-GUARDED-SCRUB-SYNTHESIS: generic control mapping

The [opt-in synthesis target](../../hw/rtl/hbm3e/GUARDED_SCRUB_SYNTHESIS.md) maps the exact tested
foreground permit port alone and as the real child of the bounded
patrol. The [receipt](evidence/b2-wave-16/w16-hbm3e-guarded-scrub-synthesis.json) records four maps at default and
narrow settings, with pinned Yosys, Slang and the explicit generic
ABC flow. It preserves native simulation as separate evidence.
No library-specific timing, controller/PHY mapping, default route
or physical claim changes the wave status.

## W16-HBM3E-GUARDED-SCRUB-PATROL-FORMAL: bounded command ownership

The [opt-in formal target](../../hw/rtl/hbm3e/GUARDED_SCRUB_PATROL_FORMAL.md) checks the exact
patrol and permit port at a two-beat geometry with an abstract
registered guard and no fairness assumption. Its [receipt](evidence/b2-wave-16/w16-hbm3e-guarded-scrub-patrol-formal.json)
binds 23 assertions, two source-hold assumptions, six separate
reachable cases, and the actual deadline-counterexample control.
Native SECDED and synthesis evidence stay separate. This does
not change default routing or close Wave 16.

## W16-DE-FIXED-GZIP-MEMBER: one bounded checked envelope

The [opt-in gzip adapter](../../hw/rtl/de/GZIP_FIXED_MEMBER.md) accepts one FLG=0 member
and binds the actual raw DEFLATE decoder. The [receipt](evidence/b2-wave-16/w16-de-gzip.json)
records **27,864 checks in 3,831 cycles** including independent CRC32
and ISIZE failures, declared truncation, surplus and two-member
rejection. LAST and provisional bytes never establish outer
success. This envelope alone does not publish memory, change
default codec routing, or close Wave 16.

## W16-DE-GZIP-GUARDED-RECORD-COMMIT: one acknowledged full record

The [guarded gzip record](evidence/b2-wave-16/w16-de-gzip-guarded-record-commit.json) passed 21,359 checks. It stages
one 64-byte record privately, rejects separate late CRC32 and ISIZE
failures without a destination write, and credits bytes only after
the matching clean write acknowledgment. A separate guard client
read back the committed record from modeled memory. The [design](../../hw/rtl/de/GZIP_GUARDED_RECORD_COMMIT.md)
sets the explicit grant and ownership limits. This is a modeled,
opt-in path and does not qualify the full wave.

## W16-DXA-GUARDED-DESCRIPTOR-SERVICE: owned transport to the real aggregate

The [guarded DXA service](evidence/b2-wave-16/w16-dxa-guarded-descriptor-service.json) passed 15,364 checks in 889 cycles.
One trusted submission stays owned across metadata publication,
the true CTA aggregate if a child accepted, and the final held
host result. The modeled HBM fixture checked both receipt orders, 14 real stock
bank writes and a genuine media failure that preserved the committed
prefix. Publication alone cannot release that lease. The [design](../../hw/rtl/dxa/v2/GUARDED_DESCRIPTOR_SERVICE.md)
explains the separate acknowledgments and externally held grants.
This remains opt-in modeled verification, not completion of Wave 16.

## W16-HBM3E-AXI-GUARDED-WINDOW-DRAIN: old host responses before a new grant

The [AXI window drain](evidence/b2-wave-16/w16-hbm3e-axi-guarded-window-drain.json) passed 2,090 checks.
It waits for the host to accept the old write response and the
last read beat before changing the native memory grant. The
fixture checked an old masked write against later modeled
readback, independent peer progress, and a write denied by the new
read-only grant. The [design](../../hw/rtl/hbm3e/AXI_GUARDED_WINDOW_DRAIN.md)
sets the local accepted-traffic boundary. No upstream queue flush,
physical qualification or Wave 16 completion is implied.

## W16-HBM3E-AXI-WINDOW-PAIR-CFG: two locally coordinated window grants

The [two-client AXI window coordinator](evidence/b2-wave-16/w16-hbm3e-axi-window-pair-cfg.json) passed
3,521 checks. It preserves existing grants on writable overlap,
allows concurrent reads under overlapping read-only grants, and
waits for the real revocation receipt before authorizing the
queued writer. The accepted write was read back from modeled memory. The [design](../../hw/rtl/hbm3e/AXI_WINDOW_PAIR_CFG.md)
limits this result to two configured clients of the same modeled
guard. It does not close Wave 16.

## W16-HBM3E-AXI-WINDOW-PAIR-APERTURE: production composition

The [production two-port AXI aperture](evidence/b2-wave-16/w16-hbm3e-axi-window-pair-aperture.json) reproduced
the existing 3,521-check workload through one actual RTL instance.
It joins the two window drains and the grant coordinator to the
shared guard and existing modeled PHY. It is opt-in and does not
switch the stock SoC memory path. The [design](../../hw/rtl/hbm3e/AXI_WINDOW_PAIR_APERTURE.md)
sets the opt-in boundary and lane coverage limits. Wave 16 remains open.

## W16-HBM3E-AXI-WINDOW-SYNTHESIS: four generic maps

The [AXI window synthesis check](evidence/b2-wave-16/w16-hbm3e-axi-window-synthesis.json) reproduced four
generic maps: default and narrow profiles of the real AXI drain
hierarchy and of the standalone two-window controller. Both runs
matched all four path-normalized design and flow fingerprints.
This adds verification, not production lines or physical results. The [design](../../hw/rtl/hbm3e/AXI_WINDOW_SYNTHESIS.md)
separates the mapped hierarchy from the controller-only cases.
Wave 16 remains open.

## W16-DXA-HBM-TWO-SLOT-READ: concurrent memory, ordered result

The [two-slot DXA reader](evidence/b2-wave-16/w16-dxa-hbm-two-slot-read.json) passed 2,090 checks.
A younger read became ready while an older physical return was
held, but the host still received the older result first. The
same run verified cross-beat assembly, correction, media faults
and an aperture reject with no lower traffic. The [design](../../hw/rtl/dxa/v2/HBM_TWO_SLOT_READ.md)
limits this to the two opt-in read slots and modeled PHY. Wave 16 remains open.

## W16-DXA-HBM-TWO-SLOT-FRAME-FEED: bounded read-ahead and ordered bytes

The [DXA read-ahead frame feed](evidence/b2-wave-16/w16-dxa-hbm-two-slot-frame-feed.json) passed 5,033 checks.
In one case, an error blocked a new request despite a free read
slot. Other cases drained already accepted younger reads. Older
clean bytes remained available and only the accepted prefix was
reported. No bytes from a
failed or discarded fragment were emitted. The [design](../../hw/rtl/dxa/v2/HBM_TWO_SLOT_FRAME_FEED.md)
sets the held-byte and accepted-read limits. This modeled checkpoint
does not close Wave 16.

## W16-DE-GZIP-READAHEAD-RECORD: checked record without a memory write

The [checked read-ahead gzip path](evidence/b2-wave-16/w16-de-gzip-readahead-record.json) passed 30,852
checks. It exposes a 64-byte record only after both real success
receipts. The fixture separates CRC, size and source failures
and exercises both receipt orders. No destination write occurs. The [design](../../hw/rtl/de/GZIP_READAHEAD_RECORD.md)
sets the accepted-receipt and private reset boundaries. Wave 16
remains open; this does not qualify physical hardware.

## W16-DE-GZIP-READAHEAD-STORE: guarded write and independent readback

The [guarded gzip writeback path](evidence/b2-wave-16/w16-de-gzip-readahead-store.json) passed 13,897 checks.
It credits 64 bytes only after the matching clean write acknowledgment.
A separate guarded port read back the stored codeword after host success;
the rejected CRC frame launched no write, and the actual write error
earned zero credit. The [design](../../hw/rtl/de/GZIP_READAHEAD_STORE.md)
sets the local grant, acknowledgment and ownership boundaries. Wave 16 remains open.

## W16-DXA-GZIP-READAHEAD-CTA-IMPORT: real stock local-memory delivery

The [gzip-to-CTA import path](evidence/b2-wave-16/w16-dxa-gzip-readahead-cta-import.json) passed
30,989 checks. A real guarded writeback receipt starts the fixed
CTA transfer. A true downstream read error preserves the 64-byte
HBM commit and reports actual CTA credits of 8, 0 and 8 bytes.
A later successful job delivers 64, 0 and 64 bytes. The [design](../../hw/rtl/dxa/v2/GZIP_READAHEAD_CTA_IMPORT.md)
describes the lease and independent credits. Wave 16 remains open.

## W16-DXA-GZIP-READAHEAD-TENSOR-IMPORT: a verified beat with a rank-five view

The [committed-beat tensor import](evidence/b2-wave-16/w16-dxa-gzip-readahead-tensor-import.json) passed 16,657 checks.
Real metadata selects rank-five im2col and SW32 for the
acknowledged 64-byte HBM beat. The two selected CTAs each
received 48 bytes, including out-of-bounds fill. A wider
descriptor span was rejected despite a larger write grant. The [design](../../hw/rtl/dxa/v2/GZIP_READAHEAD_TENSOR_IMPORT.md)
describes the programmed extent, proof and recipient boundaries. Wave 16 remains open.

## W16-HBM3E-GUARDED-RS-PATROL-SERVICE: real foreground and finite repair

The [shared RS patrol service](evidence/b2-wave-16/w16-hbm3e-guarded-rs-patrol-service.json) passed 3,022 checks.
A younger same-beat read waited for the actual modeled repair
acknowledgment, while a disjoint AXI write and read both completed.
A separate failed repair took precedence over STOP and earned no credit. The [design](../../hw/rtl/hbm3e/GUARDED_RS_PATROL_SERVICE.md)
sets the mount, admission and model boundaries. Wave 16 remains open.

## W16-DXA-RV64-CTA-MAILBOX: real kernel consumes a typed result

The [private RV64 CTA mailbox](evidence/b2-wave-16/w16-dxa-rv64-cta-mailbox.json) passed 11,548 checks.
Two stock launches of the same RV64 program used ordinary loads
and stores to consume typed test results. The successful program read
stock local memory; the failure case did not. An accepted
program ACK did not release the lease until the old core drained. The [design](../../hw/rtl/dxa/v2/RV64_CTA_MAILBOX.md)
sets the private binder, lease and fixture-only provider scope. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-CTA-SERVICE: real guarded provider for the stock core

The [guarded RV64 CTA service](evidence/b2-wave-16/w16-dxa-rv64-guarded-cta-service.json) passed 17,369 checks.
The stock program gets a typed result from the real guarded
transfer rather than a test result provider. A matched modeled
media error left one four-byte bank write and the kernel did
not read LMEM. The clean job delivered both words. The [design](../../hw/rtl/dxa/v2/RV64_GUARDED_CTA_SERVICE.md)
sets the private admission and retained-lease boundaries. Wave 16 remains open.

## W16-HBM3E-RS-SLICE-BACKING-PORT: shared guarded backing

The [RS slice backing port](evidence/b2-wave-16/w16-hbm3e-rs-slice-backing-port.json) passed 6,528 checks.
Two independent slice ports share guarded RS backing and bounded patrol.
A masked write waited for an older same-beat repair while a disjoint
read progressed; a genuine media error returned a poisoned completion.
The [design](../../hw/rtl/hbm3e/RS_SLICE_BACKING_PORT.md) describes the local ownership rules.
The coherent slice and default route remain unchanged. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-CTA-PAIR-SERVICE: two stock private owners

The [paired guarded RV64 CTA service](evidence/b2-wave-16/w16-dxa-rv64-guarded-cta-pair-service.json) passed 36,324 checks.
Two independent stock programs consumed one rank-five transfer. A real
modeled shared-source read failure left 24 bytes in each selected
local memory, and both programs reported the error without loading
it. Both owners had to drain before the next group could start.
The [design](../../hw/rtl/dxa/v2/RV64_GUARDED_CTA_PAIR_SERVICE.md) sets the private ownership limits. Wave 16 remains open.

## W16-HBM3E-RS-SLICE-SYNTHESIS: standalone generic mapping

The [RS slice synthesis checkpoint](evidence/b2-wave-16/w16-hbm3e-rs-slice-synthesis.json) reproduced three
generic netlists and passed 17 bounded SAT checks. At the leaf
interface, falsely corrected full- and zero-strobe write replies
could not retire an outstanding request. A later canonical reply
returned poison, while a genuinely partial write allowed correction.
The [design](../../hw/rtl/hbm3e/RS_SLICE_SYNTHESIS.md) explains the checked bounds. Production LOC is unchanged and Wave 16 remains open.

## W16-DXA-RV64-GUARDED-CTA-PAIR-LZ4: raw codec conformance

The [paired raw LZ4 conformance gate](evidence/b2-wave-16/w16-dxa-rv64-guarded-cta-pair-lz4.json) passed 34,927
checks. The unchanged guarded path decoded 48 bytes into each
selected SRAM. A separate decoder failure retained 32 bytes per
recipient while the underlying memory operations all completed
cleanly. Both stock programs reported the error and skipped LMEM.
The [design](../../hw/rtl/dxa/v2/RV64_GUARDED_CTA_PAIR_LZ4.md) records the actual modeled memory and program observations. No production LOC change. Wave 16 remains open.

## W16-DXA-GUARDED-CTA-TXBAR-BRIDGE: actual stock local barrier

The [guarded stock-local transaction barrier bridge](evidence/b2-wave-16/w16-dxa-guarded-cta-txbar-bridge.json)
passed 5,111 checks. Genuine stock barrier operations accepted
EXPECT and ARRIVE before the bridge issued one stock barrier
notification. A matched modeled read failure retained its four-byte
local-memory prefix but did not release the barrier.
The [design](../../hw/rtl/dxa/v2/GUARDED_CTA_TXBAR_BRIDGE.md) defines the private trust boundary. Full core firmware, system coherence and Wave 16 remain open.

## W16-DXA-RV64-GUARDED-CTA-TXBAR: private core firmware

The [private RV64 firmware and TXBAR test](evidence/b2-wave-16/w16-dxa-rv64-guarded-cta-txbar.json) passed
23,144 checks. In the isolated core build, successful firmware waited
at the actual stock barrier, resumed on one TXBAR, and loaded the
completed local data. The failed kernel read a typed error reporting
four committed bytes, skipped WAIT and the local load, and drained
without clearing the quarantined barrier.
The [design](../../hw/rtl/dxa/v2/RV64_GUARDED_CTA_TXBAR.md) defines the source-bound private core. No default integration or production LOC change. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-TXBAR-SERVICE: reusable private owner

The [reusable guarded RV64 TXBAR service](evidence/b2-wave-16/w16-dxa-rv64-guarded-txbar-service.json) passed
24,084 checks. It held the accepted descriptor stable while the host
changed inactive inputs, required a matching drain certificate, and
kept the successful barrier leased through the held host receipt.
A modeled read failure retained four committed bytes and stayed
quarantined after the error receipt retired.
The [design](../../hw/rtl/dxa/v2/RV64_GUARDED_TXBAR_SERVICE.md) describes trusted placement and retirement. Wave 16 remains open.

## W16-DXA-GUARDED-CTA-ROLE-PROJECTOR: independent typed recipients

The [grouped CTA role projector](evidence/b2-wave-16/w16-dxa-guarded-cta-role-projector.json) passed 9,672 checks.
One true raw terminal is preserved while each recipient can take
its own typed result. A matched modeled source read error left
32 committed bytes in slot 0 and 24 in slot 2; actual SRAM
readbacks verified each prefix and the untouched middle slot.
The [design](../../hw/rtl/dxa/v2/GUARDED_CTA_ROLE_PROJECTOR.md) separates original transport evidence from role results. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-ROLE-TXBAR-ENDPOINT: one real private core

The [private RV64 grouped role endpoint](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-txbar-endpoint.json) passed 23,127 checks.
One real stock RV64 core took its typed result, issued WAIT, woke on
one stock TXBAR and loaded destination SRAM while its peer result and
the original group receipt remained held. A modeled read failure left
32 committed bytes on the core's role and 24 on the peer. The failed
firmware issued no WAIT or destination-SRAM load, the scheduler did
not wake, and the owned slot stayed quarantined. The peer is a live sink, not a second stock core.
The [design](../../hw/rtl/dxa/v2/RV64_GUARDED_ROLE_TXBAR_ENDPOINT.md) separates private architecture from common group retirement. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-ROLE-PAIR-SERVICE: two real private cores

The [paired private RV64 role service](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-service.json) passed 53,478 checks.
Two real private stock cores each completed first in a different group
while the other's mailbox read was held. Across two successful groups,
the cores independently waited, woke and loaded their own SRAM. One
modeled source read failure left 32 and 24 bytes in the two selected
SRAMs. Neither failed core waited, woke or loaded destination data.
Successful groups retired both members together after host acceptance;
the failed group did not admit a new lease.
The [design](../../hw/rtl/dxa/v2/RV64_GUARDED_ROLE_PAIR_SERVICE.md) documents atomic reclaim and typed member ownership. Wave 16 remains open.

## W16-DXA-RV64-MAILBOX-APERTURE: typed pre-cache routing

The [private RV64 mailbox aperture](evidence/b2-wave-16/w16-dxa-rv64-mailbox-aperture.json) passed 4,406 checks
against the real P53 mailbox and stock DCR flush producer. Equal
native tags stayed associated with their original ports. A held
private read kept the flush from advancing, and an ordinary posted
write did not release the owner until its separate completion
certificate arrived. The ordinary backing was modeled; the fixture
did not execute firmware or qualify a production core route.
The [design](../../hw/rtl/dxa/v2/RV64_MAILBOX_APERTURE.md) separates tag debt, fence order and trusted posted-store retirement. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-ROLE-ISLAND: one opt-in production island

The [opt-in production stock RV64 island](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-island.json) passed 28,891 checks.
Real RV64 firmware read ordinary data before its private mailbox claim.
Successful firmware waited, woke on the actual stock TXBAR and loaded
its destination SRAM; a modeled guarded read failure did not wake it.
Two real posted firmware outputs had to retire in modeled ordinary
backing before their independently attested owner drains. Separate
stock probes observed unsupported global and legacy requests without
granting their hardware handshakes.
The [design](../../hw/rtl/dxa/v2/GUARDED_ROLE_ISLAND.md) separates actual local stock wiring from outside-owner attestations. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-ROLE-PAIR-TILE: opt-in paired production islands

The [opt-in RV64 role-pair tile](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-tile.json) passed 54,293 checks
with two actual stock processors. The first processor to finish changed
across two successful groups while an actual peer instruction return
was withheld. Four stock WAIT/TXBAR sequences woke and read back local
SRAM. One modeled source failure preserved 32 bytes in each selected
stock SRAM and neither failed kernel waited, woke or read destination
SRAM. Both successful groups retired only after both lane drains
and the genuine host receipt. Ordinary backing and the guarded PHY
were modeled.
The [design](../../hw/rtl/dxa/v2/GUARDED_ROLE_PAIR_TILE.md) documents guarded boot, external backing attestation, and atomic group retirement. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-ORDINARY-DMEM: native ordinary D backing

The [native ordinary RV64 D-memory adapter](evidence/b2-wave-16/w16-dxa-rv64-guarded-ordinary-dmem.json) passed
5,146 checks through the real HBM guard/controller and a modeled PHY.
A masked store preserved every other byte in its physical beat. An
independent read completed while the final PHY write was held; the real
stock DCR's local D-side fence stayed pending until that matching write
acknowledgment. Three modeled media failures and separate bad echoes
did not produce a new successful stock result. This fixture exercises
the stock D interface and DCR block; it does not run CPU firmware.
The [design](../../hw/rtl/dxa/v2/RV64_GUARDED_ORDINARY_DMEM.md) defines local ordering, widened whole-beat grants and fault quarantine. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-ROLE-PAIR-HBM-TILE: paired production shared guarded HBM

The [five-client guarded RV64/HBM tile](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-hbm-tile.json) passed
94,803 checks with two real stock processors and one real
guard/controller using a modeled PHY. Both processors' ordinary data
now uses the same guard as the three DXA services. A held final write
blocked exact tagged owner drains even after the cores exited and other
proofs were ready. The stock I-side flush returned while the D-side and
full DCR receipt waited for that same write. Two separate ordinary media
failures parked the group. An unrelated true DXA source failure kept
32 bytes in each stock destination and did not wake either kernel.
Instruction backing and cold media were modeled.
The [design](../../hw/rtl/dxa/v2/RV64_GUARDED_ROLE_PAIR_HBM_TILE.md) defines whole-grant exclusions, stock and DXA port roles, and held physical ownership. Wave 16 remains open.

## W16-HBM3E-GUARDED-BOOT-PROVISIONER: standalone exact cold readback

The [guarded HBM boot provisioner](evidence/b2-wave-16/w16-hbm3e-guarded-boot-provisioner.json) passed 12,003
checks. Through the real guard/controller and a modeled PHY, the host
wrote every word in three selected windows and the provisioner read
each one back for a clean full-beat comparison. Real media errors,
a correctable read, and a clean ECC codeword with wrong data did not
qualify boot. A held success receipt did not mount until host
acceptance, and accepting one during a current transport fault did
not mount. This is a standalone boot block, not a CPU boot test.
The [design](../../hw/rtl/hbm3e/GUARDED_BOOT_PROVISIONER.md) documents one-shot ownership, real readback and independently held reports. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-ROLE-PAIR-BOOT-TILE: shared cold boot and paired runtime

The [shared boot and paired RV64 tile](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-boot-tile.json) passed
78,047 checks through one real HBM guard/controller with a
modeled PHY. The host provisioned the cold memory and both stock
processors then used it without resetting or reseeding the controller.
A bad physical write, clean-but-wrong readback, or a fault at acceptance
of a held success receipt could not authorize runtime. Metadata could
not overlap any of the prepared payload, even outside the current
job's subset. The existing five-client command also reproduced its
full 94,803-check result on the shared
fabric without enabling the boot client.
The [design](../../hw/rtl/dxa/v2/RV64_GUARDED_ROLE_PAIR_BOOT_TILE.md) documents exact boot-to-runtime mode conversion and legacy behavior. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-INSTRUCTION-MEM: standalone read-only stock instruction backing

The [guarded stock RV64 instruction endpoint](evidence/b2-wave-16/w16-dxa-rv64-guarded-instruction-mem.json) passed
3,112 checks. It returned the requested 32-bit word
and complete stock tag through the real guard/controller with a
modeled PHY. The actual stock I-side flush waited for both the
lower read and the held upper response. A genuinely corrected
read returned the right word, while a separate genuine media
failure produced no instruction or local fence completion.
This is an isolated stock-shaped I endpoint with no CPU execution.
The [design](../../hw/rtl/dxa/v2/RV64_GUARDED_INSTRUCTION_MEM.md) documents complete fetch bounds, local stock DCR ordering and held typed faults. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-ROLE-PAIR-EXEC-TILE: two stock instruction paths on the shared guard

The [paired RV64 execution tile](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-exec-tile.json) passed **74,990 checks**.
One HBM guard with a modeled PHY loaded two distinct stock programs
and their data at cold boot. Two stock processors then fetched **98 real
instruction reads** through their private guarded ports without a board
instruction responder. The run verified real local I/D flush receipts,
two ordinary stores, 12 stock SRAM commits and host-accepted group
retirement. The five- and six-client targets reproduced their previous
94,803- and 78,047-check results byte-for-byte.
The [design](../../hw/rtl/dxa/v2/RV64_GUARDED_ROLE_PAIR_EXEC_TILE.md) documents the integration, exact compatibility scope and remaining qualification. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-ROLE-PAIR-EXEC-MEDIA: matched failure with independent read debt

The [paired RV64 instruction media-failure test](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-exec-media.json) passed
**72,268 checks**. A matching physical failure on the
role-1 instruction read produced one held, typed fault and no stock
instruction. While runtime admission stayed closed, the independent,
already-issued role-0 EXIT read completed normally. The fixture left
a separate genuine D write and the failed instruction's stock debt
outstanding; it did not certify group retirement or reset recovery.
See the [design](../../hw/rtl/dxa/v2/RV64_GUARDED_ROLE_PAIR_EXEC_TILE.md) for the scoped test and limitations. Wave 16 remains open.

## W16-HBM3E-AXI-GUARDED-READ-AHEAD: ordered read credits

The [guarded AXI read-ahead endpoint](evidence/b2-wave-16/w16-hbm3e-axi-guarded-read-ahead.json) passed **1,670 checks**.
It gathered two real reads through one guard and a modeled PHY. The younger
completion arrived first, but the host received the original order;
24 cycles with RVALID held and RREADY low did not free a third credit. The same
run checked real masked-write completion and readback, a matching
read error reported as zero/SLVERR, and three aligned geometry rejections (4 KiB crossing, high start,
and high end) with six zero response beats and no physical read.
The [design](../../hw/rtl/hbm3e/AXI_GUARDED_READ_AHEAD.md) records the declared host subset and remaining scope. Wave 16 remains open.

## W16-DE-GZIP-READAHEAD-STORE-128: exact two-beat guarded write completion

The [128-byte guarded gzip store](evidence/b2-wave-16/w16-de-gzip-readahead-store-128.json) passed **26,343 checks**.
It held the true footer after all output bytes were staged, waited
for real full-beat write acknowledgments, and read back both beats
through a separate guard client. A bad CRC caused no writes. An
upper write error returned only 64 acknowledged bytes, not full
success. All four existing 64-byte gzip workloads reproduced their
prior output exactly.
The [design](../../hw/rtl/de/GZIP_READAHEAD_STORE_128.md) records the fixed-size record and confirmed prefix boundary. Wave 16 remains open.

## W16-DXA-GZIP-READAHEAD-TENSOR-IMPORT-128: paid-span rank-five tensor source

The [128-byte gzip tensor import](evidence/b2-wave-16/w16-dxa-gzip-readahead-tensor-import-128.json) passed **51,270 checks**.
Two full guarded write acknowledgments made exactly 128 bytes
available to the existing rank-five descriptor fetcher. A descriptor
whose fifth-axis stride exceeded the paid span was rejected even
though the write window was larger. A real upper write error gave
64 bytes of qualified credit and started no fetch or CTA.
The valid transposed case read both payload halves and committed
64 real stock local-memory writes across the two selected lanes.
The default 64-byte tensor run reproduced its original output exactly.
The [design](../../hw/rtl/dxa/v2/GZIP_READAHEAD_TENSOR_IMPORT_128.md) records the wired guard/CTA progression and modeled proof. Wave 16 remains open.

## W16-HBM3E-BANKED-GUARDED: separate guarded lane ownership

The [banked guarded HBM wrapper](evidence/b2-wave-16/w16-hbm3e-banked-guarded.json) passed **1,909 checks**.
Three peer lanes completed actual work while lane zero's physical
read command was held, and again while its accepted read still
owed a physical return. Peer lanes accepted three refresh commands
in each modeled stall. A same-client duplicate tag remained blocked through a
nine-cycle host response hold; a separate real masked write
preserved the unselected bytes on readback.
The [design](../../hw/rtl/hbm3e/BANKED_GUARDED_CHANNELS.md) records the address ownership and PHY holds verified in that checkpoint. The separate native-capacity result follows. Wave 16 remains open.

## W16-HBM3E-BANKED-GUARD-CAPACITY: measured full native lane under modeled traffic

The [native queue-capacity comparison](evidence/b2-wave-16/w16-hbm3e-banked-guard-capacity.json) used the same
four-lane geometry with one native controller slot per lane and a
real held lane-zero return in both topologies. Three peers completed reads during the actual native
VALID-without-READY block in the banked topology. In the unchanged
shared topology, the peers were admitted but none issued or completed
a data read until lane zero could advance. Healthy lane refresh
continued in both, and both drained all five genuine requests.
This is a verification-only checkpoint, not a throughput benchmark.
The [design](../../hw/rtl/hbm3e/BANKED_GUARD_CAPACITY_PROOF.md) differentiates the paired dispatch observations from physical timing. Wave 16 remains open.

## W16-HBM3E-BANKED-SECDED-PATROL-SERVICE: guarded maintenance per lane

The [banked SECDED patrol service](evidence/b2-wave-16/w16-hbm3e-banked-secded-patrol-service.json) passed **2,251 checks**.
Two opted-in patrols corrected and rewrote real modeled codewords
through separate guards. One genuine uncorrectable read produced a
typed failure and no rewrite. A younger same-beat foreground read
was admitted by its lane guard but did not issue natively until the
matching repair write completed. The peer repair and clean readback
completed while that write return was still owed.
The [design](../../hw/rtl/hbm3e/BANKED_SECDED_PATROL_SERVICE.md) keeps the physical/media and source limits explicit. Wave 16 remains open.

## W16-HBM3E-BANKED-SECDED-SPAN-SERVICE: contiguous physical spans

The [banked SECDED span service](evidence/b2-wave-16/w16-hbm3e-banked-secded-span-service.json) passed **2,515 checks**.
Five genuine reads covered the last five beats below the aligned
4 GiB exclusive boundary without wrapping. A separate three-stripe requested span paid
only the two capped reads. A genuine uncorrectable lane did not
retire the group while another lane's correction write was owed.
A malformed span generated no demand traffic; refresh stayed
independent.
The [design](../../hw/rtl/hbm3e/BANKED_SECDED_SPAN_SERVICE.md) keeps the physical/media and source limits explicit. Wave 16 remains open.

## W16-HBM3E-BANKED-RS-CODEWORD-TOP: four independent modeled RS1 lanes

The [four-lane guarded RS codeword path](evidence/b2-wave-16/w16-hbm3e-banked-rs-codeword-top.json) passed **5,356 checks**.
It verified two full modeled repair writes, one corrected ordinary
read with no rewrite, and one known uncorrectable read. Four peer
requests retired, and the three peer lanes accepted refresh, while
a distinct lane-zero native request was held behind an unpaid
repair. A separate same-beat read stayed behind the real rewrite
terminal. A rejected format declaration kept data closed while
all four lane schedulers still refreshed.
The [design](../../hw/rtl/hbm3e/BANKED_GUARDED_RS_CODEWORD_TOP.md) keeps the physical/media and source limits explicit. Wave 16 remains open.

## W16-HBM3E-BANKED-RS-PATROL-SERVICE: lane-local modeled RS1 patrols

The [banked RS patrol service](evidence/b2-wave-16/w16-hbm3e-banked-rs-patrol-service.json) passed **6,016 checks**.
All four lanes refreshed while the format was unbound, with no
patrol or foreground admission. Three lanes later ran patrols.
A paused lane accepted its own tagged RESUME while a peer's
repair write was still owed. A genuinely blocked foreground offer
deferred its target patrol, with the pressure signal confined to
that lane. The two held patrol
results kept independent credit, and a separate known
uncorrectable read returned a typed media failure without rewrite.
The [design](../../hw/rtl/hbm3e/BANKED_GUARDED_RS_PATROL_SERVICE.md) keeps the physical/media and source limits explicit. Wave 16 remains open.

## W16-HBM3E-AXI-BANKED-SECDED-PATROL-TOP: banked AXI duplex access and SECDED ordering

The [banked AXI SECDED path](evidence/b2-wave-16/w16-hbm3e-axi-banked-secded-patrol-top.json) passed **3,049 checks**.
An older read of a scrubbing beat waited behind the true repair
return. A younger read paid its guard receipt but could not pass
the older host beat or free a third credit. An independent masked
write returned B, and peers accepted refresh, while the repair
was still owed. The last aligned beat below 4 GiB wrote and read
back on lane three. Out-of-range and in-range page crossings
returned their respective AXI errors without demand traffic.
The [design](../../hw/rtl/hbm3e/AXI_BANKED_GUARDED_SECDED_PATROL_TOP.md) keeps the physical/media and source limits explicit. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-ROLE-PAIR-EXEC-SNAPPY: rank-five stock verification

The [stock-role Snappy verification](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-exec-snappy.json) passed **132,744 checks**.
The rank-five raw stream produced 48 bytes and committed exact
swizzled writes to each selected stock bank. Both roles woke on
their real barriers and each executed an independently checked
load. The second job used clean modeled memory but contained an
invalid zero-distance copy. It paid the declared input tail,
reported a real typed error, and produced no tensor writes, wakes,
or successful group retirement. No production logic changed.
The [verification design](STOCK_ROLE_PAIR_SNAPPY_VERIFICATION.md) states the source, fixture and platform boundaries. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-ROLE-PAIR-EXEC-DEFLATE: fixed and dynamic DEFLATE on both stock roles

The [stock-role DEFLATE verification](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-exec-deflate.json) passed **187,903 checks**.
One fixed-Huffman and one dynamic-Huffman raw block each produced
the independently checked 32 bytes. Each job committed 32 bytes to
each selected bank. In each job, both roles woke on their real
barriers and each executed one independently checked stock load. Both groups
retired under distinct identities without a second boot. This was
verification only; no production logic changed.
The [verification design](STOCK_ROLE_PAIR_DEFLATE_VERIFICATION.md) states the source, fixture and platform boundaries. Wave 16 remains open.

## W16-DXA-GZIP128-STOCK-PAIR-IM2COL-SERVICE: staging and stock ownership

The [gzip128-to-stock im2col service](evidence/b2-wave-16/w16-dxa-gzip128-stock-pair-im2col-service.json) passed **40,120**
checks on its success path and **15,158** on an independent
matched upper-write-error run. The stock pair did not start until
the exact 128-byte scratch store was acknowledged and checked.
It used real im2col source reads and committed 48 bytes to stock LMEM
in each selected CTA (slots 0 and 2). Each role executed one checked
stock LMEM load after its own wake.
Scratch was released after the original group result and native
retirement. On upper-write failure the modeled lower 64-byte
prefix remained, and no stock launch or scratch release occurred.
The [design](../../hw/rtl/dxa/v2/GZIP128_STOCK_PAIR_IM2COL_SERVICE.md) states the source, board and scratch ownership boundaries. Wave 16 remains open.

## W16-DXA-AF4S-STOCK-PAIR-B-LOAD: open FP4 image delivery

The [open AF4S-to-stock B-load service](evidence/b2-wave-16/w16-dxa-af4s-stock-pair-b-load.json) passed **50,936**
checks in **2,008** cycles. A fixed 89-byte N8/K32 frame
produced the exact 128-byte B plane and 32-byte scale plane in modeled
HBM. The masked scale write preserved the untouched upper 32 bytes of
its physical beat. Each selected stock CTA (slots 0 and 2) received 160
checked bytes in local memory and executed one checked load after its
own wake. The original group result and native retirement preceded
scratch release. The test did not read back every local-memory byte
or execute tensor arithmetic.

The [design](../../hw/rtl/dxa/v2/AF4S_STOCK_PAIR_B_LOAD.md) describes the exact image ownership lease.
Wave 16 remains open.

## W16-DXA-AF4S-MX-TRANSPORT-ERRORS: distinct physical failures

The [AF4S MX transport error comparison](evidence/b2-wave-16/w16-dxa-af4s-mx-transport-errors.json) passed
**19,229** checks when the final modeled MX write failed and
**18,978** when the read before that write failed. The second
case never issued an MX write. Both returned the same preparation error,
retained the scratch lease, and started no stock work. The existing
positive case still passed **50,936** checks. No production RTL changed.

The [test boundary](../../hw/rtl/dxa/v2/AF4S_MX_TRANSPORT_ERRORS.md) separates real modeled error propagation from future recovery.

## W16-DXA-AF4S-STOCK-PAIR-B-RECLAIM: controlled scratch reuse

The [owned AF4S scratch reclaim path](evidence/b2-wave-16/w16-dxa-af4s-stock-pair-b-reclaim.json) passed **82,771**
checks on recovery and a newer stock job. After one matched modeled MX
write error, the trusted owner authorized four guarded cleanup writes.
For each of the four cleaned beats, the newer job's normal read-modify-write
traffic verified the reclaimed bytes and untouched neighboring bytes before
writing to that beat. It then executed both
checked stock loads. Separate runs denied an old command, denied reclaim
after an MX read error, and kept scratch locked after the second cleanup
write failed. The previous healthy stock load also passed.

The [design](../../hw/rtl/dxa/v2/AF4S_STOCK_PAIR_B_RECLAIM.md) defines the ownership and error boundaries. Wave 16 remains open.

## W16-AXI-BANKED-GUARDED-RS-PATROL-TOP: mounted duplex and lane repair

The [optional AXI path to four guarded RS lanes](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-patrol-top.json)
passed **9,084** checks after mounting and **1,091**
with a rejected first format declaration. When mounted, an older
read waited for its beat's repair. A younger guard read completed
first, and an independent masked write completed, but the younger
read could not pass the older AXI response. A separate uncorrectable
read returned zero data and SLVERR without a rewrite. The rejected
format accepted no AXI transaction while all four lanes still refreshed.

See the [design](../../hw/rtl/hbm3e/AXI_BANKED_GUARDED_RS_PATROL_TOP.md) for the exact mount and AXI boundaries. Wave 16 remains open.

## W16-BANKED-GUARDED-RS-SPAN-SERVICE: widened global maintenance

The [four-lane RS span service](evidence/b2-wave-16/w16-hbm3e-banked-guarded-rs-span-service.json) passed **5,691**
checks after mounting and **1,022** with a rejected first
format. The mounted test covered the last five beats below 4 GiB
without wrapping and a capped span that dispatched only two lanes.
A lane reported an uncorrectable error, but the group waited for a
peer's genuine repair write to finish. The rejected format accepted
no span or demand operation while all four lanes refreshed.

The [design](../../hw/rtl/hbm3e/BANKED_GUARDED_RS_SPAN_SERVICE.md) states the individual lane and aggregate limits. Wave 16 remains open.

## W16-AXI-BANKED-GUARDED-RS-SPAN-TOP: host traffic and maintenance together

The [combined AXI and RS patrol path](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-top.json) passed **12,971**
checks while mounted and **1,314** when the first format
declaration was rejected. An older read waited for its beat's repair.
A younger guard read and a separate masked write completed while that
repair was owed, without letting the younger AXI response pass the older
one. Later, one new read address and four ordered read responses were
accepted while the completed span result stayed held. The rejected format
accepted neither AXI nor maintenance work; all four lanes still refreshed.

The [design](../../hw/rtl/hbm3e/AXI_BANKED_GUARDED_RS_SPAN_TOP.md) states the exact shared-domain boundaries. Wave 16 remains open.

## W16-AXI-BANKED-GUARDED-RS-SPAN-READ-PAIR-TOP: two live read IDs

The [two-read AXI/RS span path](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-read-pair-top.json) passed **17,993**
checks while mounted and **1,509** when the first format
declaration was rejected. A younger distinct ID returned a real R beat
while two older PHY reads remained owed. With its final response held,
a real preferred contender could not replace it. A third distinct AR
waited for capacity, and a matching ID waited through the old accepted
RLAST even with a spare reader. An independent masked write completed while the older final PHY read
still owed. All four AR, six R and the B handshake paid while the already
completed span's result stayed held. The rejected
format accepted neither AXI nor maintenance work; all four lanes refreshed.

The [design](../../hw/rtl/hbm3e/AXI_BANKED_GUARDED_RS_SPAN_READ_PAIR_TOP.md) defines the per-ID ownership and modeled scope. Wave 16 remains open.

## W16-AXI-BANKED-GUARDED-RS-SPAN-U64-TOP: scalar and bulk share one guard

The [scalar and bulk AXI path](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-u64-top.json) passed **14,317**
checks while mounted and **2,095** when the first format
declaration was rejected. On the final beat below 4 GiB, a real RS
repair had to finish before the scalar four-byte masked write and the
waiting bulk read. A high-alias scalar read returned local DECERR
while the true masked write was still owed. After write payment, a
full-beat bulk read and a separate lane-7 scalar read both completed
while the old scalar B stayed held. The high-alias write and wrong-lane
strobe were rejected, and a fresh bulk media read confirmed all 64
merged bytes. Before a rejected format, early scalar W did not fill
its private slot; all four modeled lanes still refreshed.

The [design](../../hw/rtl/hbm3e/AXI_BANKED_GUARDED_RS_SPAN_U64_TOP.md) defines the scalar scope and modeled boundary. Wave 16 remains open.

## W16-AXI-BANKED-GUARDED-RS-SPAN-U64-FILL-TOP: protected host upload and loan

The [protected host upload](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-u64-fill-top.json) passed **15,631**
checks while mounted and three separate cases for zero-strobe,
matched physical write error, and a rejected first format. An older
same-ID B could not pay a later arm. The actual full lower WRITE and
original accepted AXI B were separate prerequisites for the later
loan. An independent bulk read completed while the WRITE was owed,
and a real scalar audit read the filled word while B stayed held.
Five protected client writes were denied without lower work. A
real loan, matching release and later newer arm accepted in order;
an overlapping maintenance offer remained blocked. This covers
the host upload and explicit loan boundary, not stock execution.

The [design](../../hw/rtl/hbm3e/AXI_BANKED_GUARDED_RS_SPAN_U64_FILL_TOP.md) defines the guarded allocation. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-ROLE-PAIR-RS-HOST-TILE: protected host upload to stock execution

The [protected upload to two stock tensor cores](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-host-tile.json) passed
**46,875** mounted checks. The original accepted host B and a real lower
WRITE were prerequisites for the loan; an older DCR flush blocked joint
acceptance until the real matching transport returned. Two genuine metadata
writes and two reads preceded the stock payload. A scalar audit and bulk peer
read completed while the first actual payload return was held. The exact
48-byte decode was checked across six bank writes for each stock consumer.
Each role executed WAIT and TXBAR, woke, and issued one checked architectural
load. The unchanged original result and both tagged drains led to retirement,
followed by a separate checked loan release. A first payload
read failure passed **24,602** checks without producing a useful
prefix or authorizing release; no rollback is implied. The rejected-first
format passed **1,530** checks without accepting a job or data while
all four modeled lanes refreshed.

See the [design](../../hw/rtl/dxa/v2/ROLE_PAIR_RS_HOST_TILE.md) for the exact bounded scope. Wave 16 remains open.

## W16-BANKED-GUARDED-RS-P2-BACKING-TOP: packed slice-facing records

The [packed slice-facing RS adapter](evidence/b2-wave-16/w16-hbm3e-banked-guarded-rs-p2-backing-top.json) passed
**11,426** mounted checks. Two slices accepted the same local ID
independently. A peer completed while an older actual repair held the
last legal 64-byte beat below 4 GiB; the corresponding masked write
waited, then read and updated the repaired word. Exact upper and lower
readbacks confirmed the merged and unchanged bytes. Five locally invalid
records returned their original address and ID, with zero data and
error/poison and no lower operation. A zero-mask write was a genuine
logical no-op. A separate uncorrectable word and a matched modeled
transport error both returned error/poison without a rewrite.
The rejected-first format passed **1,254** checks with no
accepted records or data operations and real refresh on all four lanes.
This opt-in path shares packed record types with P2, not the legacy
fill-only response path or a physical-memory qualification.

The [design](../../hw/rtl/hbm3e/BANKED_GUARDED_RS_P2_BACKING_TOP.md) describes the explicit write-terminal contract. Wave 16 remains open.

## W16-L2-P2-GUARDED-CLEAN-FILL-TOP: actual clean lower-sector cache read

The [clean L2 read through guarded memory](evidence/b2-wave-16/w16-l2-p2-guarded-clean-fill-top.json) passed
**5,123** mounted checks. A real frozen cache miss waited for its
original physical read return while the separate typed peer completed.
The matching result fed one genuine cache-bank fill and its acknowledgment.
The original DATA_E reply stayed held. The same address under a different
transaction ID then read the actual cached bank and returned DATA_S
without another backing read. A second genuine modeled memory read failed
and produced the original poisoned cache result without a fill.
Three unsupported addresses returned tagged local errors without touching
the cache or memory. The rejected-first format passed **1,131**
checks with no application traffic and refresh on all four lanes. The
scope is the aligned lower 64-byte sector and one read-only requester.
It does not change legacy writeback, default routing, or physical gates.

The [design](../../hw/rtl/coherence/dir/L2_P2_GUARDED_CLEAN_FILL_ENDPOINT.md) describes the actual frozen cache and narrowly scoped fill contract. Wave 16 remains open.

## W16-L2-P2-GUARDED-POSTED-WRITE-OWNER-TOP: held posted-write audit

The [posted-write owner on guarded memory](evidence/b2-wave-16/w16-l2-p2-guarded-posted-write-owner-top.json) passed
**4,823** mounted checks. The original depth-two FIFO accepted
four writes and dequeued three into the new owner; dequeue did not mean
memory committed them. A separate read completed while the first write
owed a real return. The first write's held audit blocked the second
dequeue; only its actual acceptance allowed the real full-FIFO pop and
push. Two matching writes committed in the model. The third got its own
true write error and held failed audit, leaving the fourth record in the
old FIFO. The separate typed-producer case passed **2,392**
checks for real partial read-modify-write, a matched zero-mask no-op
without physical data work, and a local address rejection. The
rejected-first format passed **1,252** checks: the old FIFO
could fill, but the new owner accepted nothing, no data went to memory,
and all four modeled lanes refreshed. This does not qualify dirty-cache
coherence, legacy mixed routing or physical HBM.

The [design](../../hw/rtl/coherence/l2_slc/L2_P2_GUARDED_POSTED_WRITE_OWNER.md) describes the original frozen FIFO and explicitly owned write audit. Wave 16 remains open.

## W16-L2-P2-CLEAN-READ-POSTED-WRITE-TOP: independent clients on one guarded array

The [joint clean-read and posted-write path](evidence/b2-wave-16/w16-l2-p2-clean-read-posted-write-top.json)
passed **5,412** mounted checks. A low-window write remained
owed while a lower-sector read in the disjoint high window used the same
local ID and completed an actual frozen cache fill. A later read with a new
ID hit that cache without a second backing READ. After the real write
return, its held audit did not block a second high-window lower-sector
cache miss. The separate write-error case passed **5,684**
checks: the actual matching modeled error parked only the writer. Cold
and warm cache reads finished during the held failed audit, and another
cache miss paid after the audit while a new posted write was denied.
The rejected-first format passed **1,129** checks with no new
owner, no physical data operation, and refresh on all four modeled lanes.
The result covers the selected disjoint stripes and independent
endpoints, not writable cache aliases, legacy mixed routing, or hardware.

The [design](../../hw/rtl/hbm3e/CLEAN_READ_POSTED_WRITE_TOP.md) describes the exact disjoint windows and independently owned responses. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-ROLE-PAIR-RS-HOST-SNAPPY-TILE: protected raw Snappy

The [protected raw Snappy path](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-host-snappy-tile.json) passed
**49,379** mounted checks. An accepted host write and its original
B preceded a genuine joint stock bind. The original two metadata writes
and two reads led to five actual clean payload reads. The same stock
decoder produced 48 bytes from 30 raw Snappy bytes; each stock role
performed its own WAIT, TXBAR, wake, checked load, and owner drain.
The accepted original result and both drains allowed real group retirement,
followed by a separate checked source release. The clean-media malformed case passed **34,431**
checks. After 28 input bytes, the final matching physical read was held
while no useful bytes, DMA commit or wake were offered; consuming all
30 produced the original DISTANCE diagnostic and two stock drains,
without permitting release. The past host write was not undone.
The rejected-first format passed **1,530** checks with no
accepted job, loan or physical data and refresh on all four modeled
lanes. This is an opt-in one-beat source and raw Snappy, not a default
route, a new decoder, framed Snappy, or physical memory qualification.

The [design](../../hw/rtl/dxa/v2/ROLE_PAIR_RS_HOST_SNAPPY_TILE.md) records the admitted source and retirement scope. Generated RTL is not counted as new production LOC. Wave 16 remains open.

## W16-HBM3E-AXI-BANKED-GUARDED-RS-SPAN-U64-FILL-BURST-TOP: protected two-beat host upload

The [protected two-beat host upload](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-u64-fill-burst-top.json) passed
**6,254** mounted checks. An older same-ID AXI B did not pay a
newly armed upload. The two selected full writes earned separate real
modeled returns. An independent read and a local scalar write rejection
settled while the first selected write still owed its return. Both new
beats were read back while the selected true AXI B was held. Only after
accepting that B could the consumer take the loan. A separate checked
release allowed a strictly newer arm.

The upper zero-strobe case passed **2,366** checks: its original
OKAY B did not award a second write credit. The upper media-error case
passed **3,286** checks: the genuine failed upper write yielded
the original SLVERR B. Each retained the genuinely paid 64-byte lower
prefix without lending the allocation or rolling back the lower write.
The rejected-first format passed **915** checks with no
accepted host demand, and actual refresh on all four modeled lanes.
This checkpoint covers the opt-in protected upload and external loan,
not stock decoding, arbitrary bursts or physical memory.

The [design](../../hw/rtl/dxa/v2/HOST_FILL_BURST_OWNER.md) records the retained source and AXI ownership boundary. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-ROLE-PAIR-RS-HOST-BURST-SNAPPY-TILE: protected cross-beat raw Snappy

The [protected cross-beat raw Snappy path](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-host-burst-snappy-tile.json) passed
**71,136** mounted checks. Two distinct protected host writes and
the original accepted B preceded the actual stock handoff. The existing
decoder read 70 compressed bytes from two real modeled memory beats in
ten smaller slices, decoded 72 bytes, and committed 72 bytes to each
selected stock consumer. Two actual stock loads checked distinct words,
including the final word derived from the upper source beat. Both stock
owners drained; true group retirement preceded a separate checked release.

The matched upper-read media-error case passed **44,770** checks.
The first upper physical READ remained owed after five clean lower slices.
When that error paid, 37 bytes had decoded but only 32 bytes per selected
consumer had actually committed; track these as different counts. Both
original members reported the same typed memory error and drained, without
success-path stock loads, retirement, or source release. Earlier writes
remained part of the actual history; no rollback is claimed. The
rejected-first case passed **1,708** checks with no demand
acceptance and actual refresh on all four modeled lanes. This is an
opt-in modeled raw Snappy frame crossing two physical source beats,
not one native read crossing a beat or full stock-memory readback.

The [design](../../hw/rtl/dxa/v2/ROLE_PAIR_RS_HOST_BURST_SNAPPY_TILE.md) bounds the exact source and stock scope. Reused projected RTL adds no counted production LOC. Wave 16 remains open.

## W16-HBM3E-AXI-BANKED-GUARDED-RS-SPAN-U64-FILL-PAIR-TOP: two protected resident sources

The [two-resident protected host upload](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-u64-fill-pair-top.json) passed
**16,285 checks across 557 modeled cycles**. One real serial AXI writer
kept its first accepted AW through its original B acceptance while a peer
offered a later AW with the same numeric ID. Each slot paid its own two
final guard WRITE credits, not intermediate filter events. One source
remained loaned while its peer completed and took a separate checked
release. Four genuine modeled readbacks also checked the backing data.
In this mounted case, accepted local scalar errors did not reach the media
guard, and repeated samples of a single offered overlapping span showed
it was not accepted.

The matched upper-B physical WRITE media error passed **14,172 checks
across 487 modeled cycles**. Three of four physical WRITE attempts paid
cleanly. B returned its original AXI error, kept exactly the acknowledged
lower 64-byte prefix without granting a loan, and stayed parked while
the independent accepted A loan completed its checked release. Four
modeled readbacks checked prior data, including the unchanged B upper
beat. This does not establish general rollback. The cold case passed
**1,823 checks across 64 modeled cycles**: the first wrong-format
declaration itself was accepted, no host data or lease edge was accepted,
and all four modeled lanes refreshed. This opt-in path does not claim
concurrent AW acceptance, stock execution, default integration, or
physical HBM qualification.

The [design](../../hw/rtl/dxa/v2/GUARDED_HOST_FILL_PAIR.md) documents ownership and release. The new coordinator adds 208 counted production RTL lines; the derived wrapper and verification remain separate. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-ROLE-PAIR-RS-RESIDENT-SNAPPY-TILE: selected resident source

The [selected resident-source path](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-resident-snappy-tile.json) passed **217,659**
checks across three modeled runs. In the **155,641**-check mounted
run, one serial AXI writer prepared A and B before the existing stock pair
selected B, then A. Two increasing stock group epochs remained distinct
from the decreasing source lease epochs. Each job read ten guarded slices
from two source beats, decoded 72 bytes, and committed all 72 bytes to
each of its two selected consumers. Four real architectural loads checked
distinct words across the two jobs, not full memory readback. Each job
drained and retired before the matching checked source release. A was
submitted after B's scope cleared; its actual loan then waited behind
an older I/D/DCR exchange.

In the **59,729**-check upper-B media-error run, five lower
reads paid cleanly before the accepted typed error from the matching first
upper physical READ. The decoder reached 37 bytes, but only 32 bytes per
selected consumer actually committed. Both members reported failure and
drained. B's already acknowledged 128-byte upload remained paid. Its
stock route parked without retirement or source release. A stayed prepared
and no alternate A stock job was attempted in this failure case. The cold
run passed **2,289** checks: it accepted the wrong first declaration
as a declaration, not an open mount, accepted no data or stock demand, and
refreshed all four modeled lanes. Separately, the selector unit passed 232
checks over ten boundary cases; those are not mounted stock checks.

The [design](../../hw/rtl/dxa/v2/ROLE_PAIR_RS_RESIDENT_SNAPPY_TILE.md) describes the two lifetimes. The selector adds 194 counted production RTL lines. The projections and verification are separate. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-ROLE-PAIR-RS-RESIDENT-BUFFERED-SNAPPY-TILE: reuse within one protected source

The [protected source reuse path](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-resident-buffered-snappy-tile.json) passed **319,648**
checks across four modeled cases. In the **126,848**-check clean
case, both original source uploads preceded the two sequential stock
jobs. The twenty original payload reads still returned. Sixteen were
served from earlier clean snapshots, so the modeled payload path issued
four physical READs instead of twenty in the previous unbuffered fixture.
The four metadata reads remained physical and unchanged. Each selected
consumer received all 72 useful bytes per job. Actual architectural loads,
member drains, group retirement and checked source releases remained in
the trace. This is a transaction count for this tested scope, not measured
throughput or a new media observation for each hit.

In the **136,660**-check corrected case, the first B lower
physical READ returned a modeled RS1 codeword with one bit flipped
in one symbol; resident backing stayed clean. The original typed corrected result
passed through without filling the buffer. The
next original lower demand incurred a distinct real READ, held for
eight modeled cycles. Only its clean return filled that line. The two
groups consumed the same useful bytes and released as in the clean case.

In the **53,619**-check upper-B error case, four of the six
logical B returns were earlier lower-line hits. One genuine clean lower
READ and one genuine matching upper READ media error paid. The decoder
reached 37 bytes, but exactly 32 bytes per selected consumer committed.
B stayed parked without successful retirement or release, and A remained
prepared without a new stock submission. The cold case passed
**2,521** checks: the wrong first declaration was accepted as
a declaration, no data or stock demand was accepted, and all four modeled
lanes refreshed. Separately, the buffer unit passed 327 interface checks;
it is not part of the mounted result.

The [design](../../hw/rtl/dxa/v2/ROLE_PAIR_RS_RESIDENT_BUFFERED_SNAPPY_TILE.md) bounds immutable snapshot and correction scope. The read buffer adds 224 counted production RTL lines; projections and verification remain separate. Wave 16 remains open.

## W16-HBM3E-AXI-BANKED-GUARDED-RS-SPAN-MIXED-TOP: one host ingress

The [mixed-profile host ingress](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-mixed-top.json) passed **25,582**
checks across two modeled cases. In the **23,850**-check mounted
case, a younger scalar read returned while two original bulk reads held
three already accepted physical-model CAS operations. A held scalar
result stayed unchanged through eight samples with a real bulk result
eligible. A scalar request with the same full ID as the earlier bulk
request could not take until after the bulk final response was accepted.

The original scalar B remained held while a subsequent bulk AW/W was
blocked over 65 observations. The scalar readback still returned, and
the following bulk AW took only after actual B retirement. The modeled
backing observed 11 READs and three WRITEs, including physical-model
readbacks confirming untouched bytes following the masked scalar write.
Three locally rejected read beats and one locally rejected write result
did not reach the backing. The **1,732**-check cold case
accepted only the wrong first format declaration, not host work, and
observed one refresh on each modeled lane. Dispatcher unit tests,
including the two directed invalid-head boundaries, are separate.

The [design](../../hw/rtl/hbm3e/AXI_MIXED_PROFILE_DISPATCH.md) specifies ownership and refusal. The dispatcher adds 287 counted production RTL lines; projections and verification remain separate. Wave 16 remains open.

## W16-HBM3E-AXI-BANKED-GUARDED-RS-SPAN-MIXED-WRITE-PAIR-TOP: bounded write overlap

The [bounded two-write host path](evidence/b2-wave-16/w16-hbm3e-axi-banked-guarded-rs-span-mixed-write-pair-top.json) passed
**25,240** checks across two modeled cases. In the
**23,508**-check mounted case, one real bulk AW and one real
scalar AW with distinct full IDs were live together. The second bulk W
stayed with the older AW for eight forced wait samples, despite genuine
scalar W readiness, and through the observed first bulk WRITE return
sample. The older bulk W paid before the scalar W.

The younger scalar masked write reached its matching modeled memory
completion and offered its original B while the earlier bulk WRITE on
another modeled lane was still owed. A scalar readback paid under that
held B and older WRITE debt. Returning the bulk WRITE made both original
Bs eligible; the held scalar B stayed selected for eight samples and was
accepted first. A new scalar AW with the same full ID as the live bulk B
was refused through that B's acceptance edge, then took on a later edge.
The modeled backing saw 11 READs and three WRITEs. Actual readbacks
verified both bulk beats and all untouched bytes of the masked scalar
beat. The **1,732**-check wrong-first declaration admitted no
demand while all four modeled lanes refreshed. Separately, the writer
unit had three invocations; its malformed private-head checks did not
contribute mounted evidence.

The [design](../../hw/rtl/hbm3e/AXI_MIXED_PROFILE_WRITE_PAIR.md) specifies ordered data credits and original response ownership. The write owner adds 193 counted production RTL lines; projections and verification remain separate. Wave 16 remains open.

## W16-DXA-RV64-GUARDED-ROLE-PAIR-RS-RESIDENT-MIXED-BUFFERED-SNAPPY-TILE: protected upload credit through one host

The [mixed protected-stock ingress](evidence/b2-wave-16/w16-dxa-rv64-guarded-role-pair-rs-resident-mixed-buffered-snappy-tile.json) passed
**346,447** checks across four modeled cases. In each
mounted run, a true scalar masked write to the protected B upload
window returned its original local error with the same numeric ID as
the fill. It issued no downstream media write and earned no bulk
upload credit.

After both genuine original bulk WRITEs for B returned, a separate
scalar read used the other profile while the original bulk B stayed
held. The one matching modeled READ returned the expected eight bytes,
in their original lane, and the scalar R paid before the old bulk B.
B was still not prepared at that edge. It became eligible only after
its own original bulk B was accepted. In the **140,573**-check
clean case, real stock groups B and A then completed sequentially,
with four architectural load probes, checked drains and source
releases.

The **60,831**-check error case injected a matching error
into the later original c6 upper-B READ, distinct from the earlier
successful scalar audit of the same upper beat. The decoder reached
37 bytes; exactly 32 per selected consumer committed. B did not
retire normally or release, and A remained prepared but unlaunched.
The **142,348**-check corrected-first case preserved the
typed first c6 correction. A distinct second original READ returned
clean during B; B then A completed normally. The
**2,695**-check cold case accepted the wrong first declaration,
refused the tested data and stock offers, and observed one refresh
on each modeled lane.

The [design](../../hw/rtl/dxa/v2/ROLE_PAIR_RS_RESIDENT_MIXED_BUFFERED_SNAPPY_TILE.md) specifies private bulk ownership, local scalar denial and the separate audit. The composition reuses existing RTL instead of counting copied modules. Wave 16 remains open.

## W16-DXA-V2-GUARDED-FRAME-PAIR-READER-MOUNTED-RS: ordered whole-frame transport

The [bounded frame reader](evidence/b2-wave-16/w16-dxa-v2-guarded-frame-pair-reader-mounted-rs.json) passed
**3,401** checks across six mounted model cases.
The normal 70-byte command accepted two distinct READs on the same
foreground client. Both modeled physical requests were outstanding
before either paid. The upper return arrived first, but the reader
waited for the earlier beat and delivered 40 lower bytes, then 30
upper bytes, with correct lane positions and zero unrequested bytes.

A matching modeled upper media error still allowed the 40-byte lower
prefix, without a success LAST. A matching modeled lower media error
delivered zero bytes and the truly outstanding upper request still
drained. The media test drove each matched model error flag, not a
claim about uncorrectable RS corruption. In the corrected case,
one perturbed bit in the returned upper codeword yielded the correct
data with a usable LAST and explicit correction status. An accepted
bad span produced no memory work. When the trusted scope fault input
was asserted late, an already-offered LAST remained stable
and was accepted unchanged, while the complete request's terminal receipt
reported TRANSPORT and the 70 bytes already delivered. The receipt,
not the previously offered LAST alone, reports overall success.
Separately, all **340** isolated unit checks passed.

The [design](../../hw/rtl/dxa/v2/GUARDED_FRAME_PAIR_READER.md) specifies exact frame admission, ordered masked output and separate terminal status. The reader adds 286 counted production RTL lines. Wave 16 remains open.

## W16-HBM3E-AUDITED-FILL-PAIR: compare the original upload with clean readback

The [protected upload readback](evidence/b2-wave-16/w16-hbm3e-audited-fill-pair.json) passed
**113,311** native checks over five mounted model runs.
For each admitted audit, both original WRITE payments and acceptance
of the original public bulk B came first. The separate guarded client
then paid two dedicated c4 READs. With the original bind offered and the consumer ready,
a held audit result could not make a source available. In the clean run,
accepting the results allowed the original loans and checked releases;
A completed its readback while B still owed a lower physical-model WRITE.

A clean but different stored upper B word, encoded independently by the
memory fixture, and an actual modeled upper B audit READ error both left a
64-byte audit match prefix and no B loan or release. A separately injected
original upper WRITE error prevented B audit admission altogether. A still
completed its own audit and release in those failure cases. The first
unsupported format declaration handshook as a declaration, but did not
open memory. The held tested requests were refused and each modeled lane
refreshed once. Separately, **567**
isolated boundary checks passed. These are optional modeled upload and loan
results, not stock execution, default-route qualification, or physical memory evidence.

The [design](../../hw/rtl/dxa/v2/GUARDED_RESIDENT_UPLOAD_VERIFY.md) specifies exact captured data, readback debt and retained qualification. The auditor adds 291 counted production RTL lines. Wave 16 remains open.

## W16-DXA-AUDITED-STOCK-UPLOAD: qualified source into the existing stock tensor path

The [audited stock upload](evidence/b2-wave-16/w16-dxa-audited-stock-upload.json) passed **338,517** checks across
four mounted model runs. In the normal and later-stock-error cases, the
same B stock offer stayed unaccepted while the original bulk B was held,
through both dedicated c7 READ payments, and during eight observations
when the typed report remained unaccepted with READY low. The first stock reservation came
after that report accepted, not merely after the original write response.

In the clean run, B and A each borrowed and released its own source,
decoded 72 bytes, and completed normal stock execution and retirement.
A separately encoded clean but wrong upper B readback gave a 64-byte
audit match prefix and no B loan. A executed and released independently;
the later exact B request was held refused. In the distinct later c6
error run, B had already passed both c7 reads. The later modeled stock
read failed, after 37 transient decoded bytes and 32 committed bytes at
each selected destination. Both failure roles drained, but neither a
normal group retirement nor a source release took place. A was not
consumed. In the cold run, the unsupported declaration handshook without
opening the path, no tested demand was accepted, and each lane refreshed
once. This is an optional modeled stock integration, not a default-path
or physical HBM result.

The [design](../../hw/rtl/dxa/v2/AUDITED_RESIDENT_STOCK_UPLOAD.md) records the retained source proof and unchanged existing binding rules. This integration reuses counted production RTL. Wave 16 remains open.

## W16-HBM3E-P2-RESPONSE-OWNER: typed read and posted write completions

The [opt-in modeled K16 memory readback](evidence/b2-wave-16/w16-gzip128-tmem-verify.json) passed **51,933** checks across six runs.
It verifies 64 bytes only after a paid guarded write and a separate matching read from the modeled memory, and distinguishes clean wrong data from a read media error.
See the [design guide](../../hw/rtl/dxa/v2/GZIP128_TMEM_VERIFY.md).

The [opt-in checked K16 result export](evidence/b2-wave-16/w16-gzip128-tmem-export.json) passed **7,265** modeled checks with one full guarded write.
A modeled write error ended with zero verified bytes; the clean TMEM read mismatch and corrupt gzip each issued no destination write.
See the [design guide](../../hw/rtl/dxa/v2/GZIP128_TMEM_EXPORT.md).

The [opt-in signed K16 tile writeback and readback](evidence/b2-wave-16/w16-gzip128-tmem-retired.json) passed **5,244** modeled checks.
The separate clean-but-wrong read scenario passed **5,244** modeled checks, ending in `READ_MISMATCH` and zero public data.
The corrupt-gzip case passed **3,496** checks without destination work. See the [design guide](../../hw/rtl/dxa/v2/GZIP128_TMEM_RETIRED.md).

The [opt-in guarded gzip128 to INT8 K16 path](evidence/b2-wave-16/w16-guarded-gzip128-tmem-kpair.json) passed **3,244** modeled checks.
A checked 128-byte record supplied two real tensor-memory rows and the existing signed array.
A corrupt gzip trailer passed **2,288** rejection checks, with no stores, loads or compute. See the [design guide](../../hw/rtl/dxa/v2/GUARDED_GZIP128_TMEM_KPAIR.md).

The [opt-in two-row signed INT8 K16 tile](evidence/b2-wave-16/w16-tmem-i8-kpair.json) passed **1,045** modeled checks.
Two native tensor-memory reads fed the unchanged array. A separate upper-row ECC case passed **857** checks
with no array work issued and an exact no-tile receipt. See the [design guide](../../hw/rtl/dxa/v2/TMEM_I8_KPAIR.md).

The [opt-in coherent P2 pause and resume check](evidence/b2-wave-16/w16-p2-guarded-rs-paused.json) passed **9,732** modeled checks.
An independent coherent read completed while patrol was paused. Resume restarted the entire interval,
and an accepted disable prevented a third round. See the [design guide](../../hw/rtl/ucie/bridge/P2_GUARDED_RS_PAUSED.md).

The [opt-in coherent P2 repair check](evidence/b2-wave-16/w16-p2-guarded-rs-repair.json) passed **5,054** modeled checks.
An unrelated coherent read completed while the original corrective write was held. The same-address
read waited for the matching native write receipt before issuing. See the [design guide](../../hw/rtl/ucie/bridge/P2_GUARDED_RS_REPAIR.md).

The [opt-in coherent P2 partitioned patrol](evidence/b2-wave-16/w16-p2-guarded-rs-partitioned.json) passed **6,525** focused modeled checks.
A separate **3,459**-check simulation refused one window crossing the two permitted ranges, despite an
unrelated coherent read completing normally. See the [design guide](../../hw/rtl/ucie/bridge/P2_GUARDED_RS_PARTITIONED.md).

The [opt-in coherent P2 programmable patrol](evidence/b2-wave-16/w16-p2-guarded-rs-programmable.json) passed **5,155** modeled checks.
A new epoch waited for the first report to be accepted. An unrelated coherent read completed while
the second patrol read was held; a refill and warm hit followed. See the [design guide](../../hw/rtl/ucie/bridge/P2_GUARDED_RS_PROGRAMMABLE.md).

The [opt-in programmable patrol windows](evidence/b2-wave-16/w16-hbm3e-rs-programmable-patrol.json) passed **6,811** mounted modeled checks.
Two authorized epochs selected one and two patrol beats respectively. An independent AXI read completed
while each older report was held. See the [design and reproduction guide](../../hw/rtl/hbm3e/RS_PROGRAMMABLE_PATROL.md).

The [opt-in coherent P2 patrol](evidence/b2-wave-16/w16-p2-guarded-rs-autonomous.json) passed **4,492** modeled checks.
Two periodic patrol rounds shared the original guarded memory path with three coherent replies.
A peer read completed while the first patrol read was held. The target then refilled and hit warm
while the first patrol report was held. See the [design and reproduction guide](../../hw/rtl/ucie/bridge/P2_GUARDED_RS_AUTONOMOUS.md).

The [opt-in audited rank-five affine profile](evidence/b2-wave-16/w16-dxa-audited-affine5.json) passed **381,577** modeled checks.
Each of two uploads fed two stock consumers: 32 source bytes and 16 fill bytes per consumer.
A modeled backing-read error preserved exactly 28 acknowledged bytes per consumer; an out-of-range
offer did not start stock work. See the [design and reproduction guide](../../hw/rtl/dxa/v2/AUDITED_AFFINE5_STOCK.md).

The [opt-in autonomous logical-RS patrol](evidence/b2-wave-16/w16-hbm3e-rs-autonomous-patrol.json) passed **11,002**
modeled two-round checks and **4,815** in a matching READ-error and explicit-rearm case.
One ARM produced two rounds; the second read the modeled data cleaned by the first round.
Disable prevented a third round; the already-owned read and its original round report still completed.
See the [guide](../../hw/rtl/hbm3e/RS_AUTONOMOUS_PATROL.md).

The [opt-in guarded cold source](evidence/b2-wave-16/w16-guarded-tensor-job-cold.json) passed **48,176**
modeled end-to-end checks and **14,386** for a matching final boot READ error.
The successful run wrote and verified all three source beats through the stock guard.
In the error run, the third verification READ failed after all three writes, so the descriptor stayed blocked.
See the [guide](../../hw/rtl/dxa/v2/GUARDED_TENSOR_JOB_COLD_SOURCE.md).

The [opt-in guarded tensor job](evidence/b2-wave-16/w16-guarded-tensor-job.json) passed **38,908**
modeled end-to-end checks, **28,000** for a readable bad CRC,
and **38,324** for a matching modeled write failure.
A single job descriptor drove the real import, compute, and export stages.
The stock read remained closed until the outer success was paid. See the [guide](../../hw/rtl/dxa/v2/GUARDED_TENSOR_JOB.md).

The [opt-in protected result export](evidence/b2-wave-16/w16-guarded-gzip-tmem-i32-result-export.json) passed **37,513**
modeled write-and-refetch checks and **37,459** for a matched modeled write failure.
The independent stock AXI read refetched all 64 bytes from memory in the success case.
The offered host read address stayed unaccepted in the failure case, so no backing read or host response occurred. See the [guide](../../hw/rtl/dxa/v2/I32_RESULT_EXPORT.md).

The [opt-in I32 tile writeback](evidence/b2-wave-16/w16-guarded-gzip-tmem-i32-writeback.json) passed **25,535**
modeled store-and-readback checks and **20,236** for CRC rejection.
The separately compiled **25,591** comparison still completed all eight
real modeled result writes, but hiding one write observation from the result
owner blocked result publication and readback over the measured interval. See the [guide](../../hw/rtl/dxa/v2/I32_TILE_WRITEBACK.md).

The [opt-in INT8 tile from TMEM](evidence/b2-wave-16/w16-guarded-gzip-tmem-i8-tile.json) passed **16,668**
modeled read-and-compute checks and **14,196** for CRC rejection.
A separate **16,672** read-bound comparison changed just one returned byte,
leaving SRAM unchanged and changing exactly four predicted outputs in one tile row.
The stock array stayed in its existing broadcast mode. See the [design guide](../../hw/rtl/dxa/v2/I8_TILE_FROM_TMEM.md).

The [opt-in guarded gzip TMEM import](evidence/b2-wave-16/w16-guarded-gzip-tmem-import.json) passed **14,878**
modeled import/readback checks, plus **13,539** for CRC rejection.
A separate **14,488** comparison withheld only one write observation:
all eight modeled SRAM writes and the stock ACK still occurred, but no
result or load was authorized during the bounded comparison. See the [design guide](../../hw/rtl/dxa/v2/GUARDED_GZIP_TMEM.md).

The [optional full clean-set policy](evidence/b2-wave-16/w16-p2-clean-paired-sram-full-set-plru.json) passed **112,036** modeled SoC checks.
Two paid warm reads changed which clean line a fifth fill replaced.
The evicted line refetched through backing without rewriting its existing
directory permission. The control without warm updates diverged at the
bank write offer, before acceptance. The default and dirty behavior
remain unchanged; see the [design guide](../../hw/rtl/coherence/l2_slc/P2_CLEAN_FULL_SET_PLRU.md).

The [optional clean demand repair](evidence/b2-wave-16/w16-p2-clean-paired-sram-demand-repair.json) passed **56,782** modeled SoC checks.
A correctable SRAM read repaired the affected word locally before the
normal response paid. The next read used the repaired row, reported
no correction, and did not trigger more backing traffic. The original
no-repair control offered a corrected endpoint hit without a scrub acknowledgment.
The checker stopped before accepting it; no public result was sampled.
The [design guide](../../hw/rtl/coherence/l2_slc/P2_CLEAN_DEMAND_REPAIR.md) separates this modeled result from physical qualification.

The [optional clean-fill placement](evidence/b2-wave-16/w16-p2-clean-paired-sram-empty-way.json) passed **51,075** checks.
An occupied clean way kept both sectors in SRAM rows 4 and 5 while a
different line in the same data-SRAM set used empty row 0. The three later warm
reads required no further backing reads. A separately compiled fixed-way
control diverged at B's bank-write offer before that write was accepted.
The [design guide](../../hw/rtl/coherence/l2_slc/P2_CLEAN_FILL_EMPTY_WAY.md) describes the unchanged default and dirty handling.

The [buffered P2 structural target](evidence/b2-wave-16/w16-p2-clean-paired-buffer-structural.json) accepted the production SoC with **80 ordered RTL inputs**.
The retained netlist contains **eight 8-by-72 directory memories** and
**four 16-by-576 stock data memories**. Yosys reported zero structural
problems before the topology check. This is not technology mapping,
timing, or hardware qualification.

The [optional buffered P2 hardware target](evidence/b2-wave-16/w16-p2-clean-paired-buffer-hardware-profile.json) elaborated the production SoC root with **71 ordered RTL inputs** and
**88 actual frontend reads**, including support headers and tools.
It builds through the ordinary hardware Make entry point without
a testbench, C++ driver, or fault variant; default hardware and
simulation targets are unchanged. This is elaboration, not a native or hardware result.

The [buffered readback fault check](evidence/b2-wave-16/w16-p2-clean-paired-buffer-verify-fault.json) passed **58,393** checks in each independently linked mounted run.
The younger distinct-line request was genuinely accepted before the
older directory write. When the selected readback check failed, the
older clean NACK was held and accepted unchanged. The buffered
request remained pending, unoffered, and unanswered through that
payment and eight later samples. This is not recovery or hardware qualification.

The [optional same-home ingress buffer](evidence/b2-wave-16/w16-p2-clean-paired-buffer-guarded-rs-soc.json) passed **52,885** checks in each independently built mounted set,
across two clean GETS scenarios. A different line was captured while
the older modeled read was still owed. It made no offer to the mesh
until after the predecessor's guarded return was accepted, and paid
while the older public result was held. The same-line control stayed
unaccepted through the older public payment. The downstream
transport kept one owner per home; this is not a throughput measurement.

The [paired release readback fault check](evidence/b2-wave-16/w16-p2-clean-paired-release-verify-fault.json) passed **61,760** checks in each independently linked mounted run.
A real directory write in the model was followed by one test-only
decoder-input error on its same-way reread. The exact verification
failed and kept the public result a NACK while the written row
persisted. The other home completed a warm request; the failed home
remained parked after its NACK was accepted. This does not qualify rollback or recovery.

The [optional atomic paired cache-line release](evidence/b2-wave-16/w16-p2-clean-paired-release-guarded-rs-soc.json) passed **66,874** checks in each independently linked mounted run.
A reader of only one half received a clean rejection without changing
the shared permission row. Two successful paired releases each used
one real same-way write and verified reread: the first preserved the
other reader, and the last cleared the row. The public held ACK kept
the same-line contender fenced until the older ACK was accepted. The release
itself issued no storage request. The 135 standalone policy checks are separate.

The [mounted paired-permission fault checks](evidence/b2-wave-16/w16-p2-clean-paired-permission-mount-faults.json) passed **70,056** checks in each direct or freshly configured two-model set.
A matched modeled READ error paid a held clean NACK without failed-home
directory access or data installation. A separately simulated correctable
directory lookup denied the one selected request without mutation, then
a fresh unaffected request paid DATA_S after a warm hit and verified
permission reread. These tests do not add production code or qualify hardware recovery.

The [optional P2 paired permission mesh](evidence/b2-wave-16/w16-p2-clean-paired-permission-guarded-rs-soc.json) passed **55,958** checks in each independently linked mounted run.
Two cores acquired clean read permissions for opposite halves of one
physical line, with independently observed valid data rows and a
common directory way. The last lower release left the upper permission
and data intact; the last upper release cleared metadata only. The
other home paid a genuine response while the older lower modeled read
was still owed. The protocol waits for actual data and permission
receipts before granting. Separate pin-level guard and coordinator
tests do not imply hardware or mounted fault recovery.

The [optional L2 clean paired permission directory](evidence/b2-wave-16/w16-l2-clean-paired-permission-dir.json) passed **6,729** checks per direct or configured verification set.
The standalone controller stores independent lower and upper reader
masks in one ECC-protected physical RAM row; the final lower release
preserved the upper reader. An `APPLIED` mutation receipt required a
write and separate verified same-way reread. Four separately compiled
diagnostics exercised corrected, uncorrectable and malformed read
returns, including verification failure after a real write without
granting permission or claiming rollback. A separate generic structural
check retained four 8-by-72 memories in the default geometry. This is
not a live SoC mount, default routing, or hardware qualification.

The [optional disjoint clean P2 windows](evidence/b2-wave-16/w16-p2-disjoint-clean-guarded-rs-soc.json) passed **31,323** checks per direct or configured verification set.
The two homes separately served lower and upper sectors over the same
mesh, including warm SRAM hits and real directory-only reader releases.
The upper request completed while the modeled lower READ error was still
withheld, then served a warm SRAM read after that error paid. In a
separately compiled overlapping-window
case, the wrapper withheld public READY and downstream VALID while all
four modeled lanes still refreshed. The separate leaf exercised **1,425,408**
policy input combinations. This is not same-line mixed-sector authority,
default routing, dirty ownership, or physical qualification.

The [optional upper clean reader release](evidence/b2-wave-16/w16-p2-upper-clean-release-guarded-rs-soc.json) passed **23,970** checks in each of two independently linked mounted runs, including
`make wave16-p2-upper-clean-release-guarded-rs-soc` with a fresh configured build.
The first real same-way PUTS update kept the peer reader; the final PUTS
waited through acceptance of the previous acknowledgment and invalidated
only that directory permission. A new GETS then used retained upper SRAM
without another modeled backing read. Another **21,723** isolated checks
and a compiled early-admission control tested the guard's response types
and acceptance fence. This option adds no dirty writeback, mixed-half
ownership, snoops, default routing, or physical HBM qualification.

The [optional upper clean P2 mesh](evidence/b2-wave-16/w16-p2-upper-clean-guarded-rs-soc.json) passed **17,237** checks
in each of two fresh mounted builds, including
`make wave16-p2-upper-clean-guarded-rs-soc`. Two real RTL mesh paths
carried equal-ID upper reads from separate modeled core ports. The
younger port's public response paid while the older modeled READ was
still owed.
Two later warm upper requests used actual SRAM rows without a new
backing READ. A separate matched modeled upper READ error returned a
clean NACK without installing a row. This is an opt-in upper GETS
profile, not default routing, release, writes, snoop service, or
physical HBM qualification.

The [optional failed-pair receipt detachment](evidence/b2-wave-16/w16-dxa-stock-failed-pair-receipt-detachment.json) passed
**1,432,858** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-pair-receipt-detachment`. The actual original
public host and later private pair responses paid separately. After a
genuine paid P127 success and distinct command, the original collector
cleared all three real receipt-valid bits on a single checked edge, keeping the
receipt data, both endpoint tombstones, active route and old leases.
A genuine P127 BAD_COMMAND, with no route-state transition, left the
collector intact. A separate **103,559**-check native simulation
blocked otherwise payable ACK payment on a late sealed DCR without undoing
the collector's state. No resource release or reuse is claimed.

The [optional failed-source route custody transition](evidence/b2-wave-16/w16-dxa-stock-failed-source-route-custody.json) passed
**1,225,217** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-source-route-custody`. A true paid P126
success and a separate command moved the actual selector into
FAILED_ROUTE_CUSTODY while retaining its original active route,
source and metadata windows, binder, both lender leases, and peer.
A genuinely paid P126 BAD_COMMAND, with no binder-state transition,
did not authorize the selector change. In a separate **103,069**-check
native test, current sealed DCR blocked an otherwise payable selector
acknowledgment payment without undoing the observed state. No release, reset,
or reuse is claimed.

The [optional failed-source binder custody transition](evidence/b2-wave-16/w16-dxa-stock-failed-source-binder-custody.json) passed
**1,018,637** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-source-binder-custody`. After the true paid
P125 success and a separately accepted command, the actual binder for
the selected 128-byte source entered FAILED_CUSTODY, still active under
its original group epoch and both member sequences. The prior lender
state, peer, old lender leases, and held route were unchanged. A genuine
paid P125 BAD_COMMAND, with no lender-state transition, did not establish
binder authority. A separate **102,540**-check
native test blocked an otherwise payable binder acknowledgment on a
current sealed DCR offer while retaining the observed binder state.
There is no release, rearm or reuse.

The [optional failed-source lender custody transition](evidence/b2-wave-16/w16-dxa-stock-failed-source-lender-custody.json) passed
**812,835** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-source-lender-custody`. After the true paid
P124 OK and a separate exact administrative command, the actual selected
128-byte lender moved to FAILED_HELD and withdrew its stored prepared
bit. Both original leases, epochs, paid write/B history and peer state
were retained. A held newer arm stayed denied without blocking the separate
transition. A genuine matched upper WRITE error granted no custody authority.
A separate **102,168**-check native test blocked the otherwise eligible
lower acknowledgment on a current sealed DCR offer while retaining the
actual FAILED_HELD state. No source was released or made reusable.

The [optional failed-source logical maintenance](evidence/b2-wave-16/w16-dxa-stock-failed-source-window-maintenance.json) passed
**610,487** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-source-window-maintenance`. After the real
P123 receipt was accepted, a distinct explicit command verified two
full-strobe zero writes and two protected readbacks in the selected modeled
128-byte window. The matched upper WRITE error confirmed only the lower
write and made no readback requests. Both cases preserved the peer, failed
group and original source loan, without release, restart or reuse. A
separate **101,791**-check native test blocked success on a current sealed
DCR offer after all four clean payments, while retaining the actual write
and readback progress. This does not claim erase, reader isolation or
physical memory qualification.

The [optional failed-source audit revocation](evidence/b2-wave-16/w16-dxa-stock-failed-source-audit-revoke.json) passed
**408,995** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failed-source-audit-revoke`. The modeled upper-B
READ fault left both earlier resident audits in place. Only after the
host actually accepted the matching P122 snapshot receipt did the real
auditor update the selected qualification mask from `11` to `01`. The
separate typed receipt remained held for eight cycles. Both original audit
record epochs, the peer's qualification, the modeled source bytes and the
failed source lease were retained. No source was released or made reusable.
A separate **94,906**-check test verified that a real current DCR offer
blocked an otherwise eligible write and retained `11`.

The [optional failed-source snapshot invalidation](evidence/b2-wave-16/w16-dxa-stock-snapshot-disposal.json) passed
**401,368** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-snapshot-disposal`. In the modeled upper-B READ
failure, the original P121 execution-abort receipt was accepted before one
actual selected snapshot validity update from `01` to `00`. The matching
disposal receipt was held separately before acceptance. It removed cached
read authority only. The modeled backing bytes, selected source loan,
failed group fence and sticky original media error were retained. It did
not erase data, release the source, or start another job. A separate
**92,436**-check live control-offer test blocked the otherwise eligible
invalidation on the same edge and kept the old valid mask.

The [optional stock DXA execution-abort checkpoint](evidence/b2-wave-16/w16-dxa-stock-abort-tombstone.json)
passed **393,798** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-abort-tombstone`. Only the directed modeled media
failure took the new path. The two independently accepted P120 discard
receipts were both required before the paired endpoint states recorded
one execution abort. The host accepted its separate abort receipt after
both recorded states were observed. The original failed group and selected
source ownership remained fenced: no ordinary retirement, source release,
barrier phase write, wake, or new job followed from the abort. A separate
**90,018**-check native test verified that a real modeled lane's unowned
completion blocked an otherwise eligible abort edge. This does not qualify
physical HBM or recovery of the failed job.

The [optional paid stock DXA barrier discard](evidence/b2-wave-16/w16-dxa-stock-failure-discard.json)
passed **373,087** checks in each of two fresh mounted builds, including
`make wave16-dxa-stock-failure-discard`. The decoder emitted 37 transient
bytes, while each selected destination committed exactly 32 bytes before
the matching modeled upper backing READ error paid. The original
unsuccessful host result and the matching role
drains paid before each real reserved barrier state RAM was cleared. Both
receipts were held independently. Neither discard wrote the phase port,
woke a warp, retired the group, or released the source. A separate real stock
barrier fixture passed **1,552** checks including ordinary local reuse of its
slot after discard; it is not a second full-stock job or recovery proof.
Generated copies do not count toward the production LOC target.

The [optional ownerless dirty-resident read drain](evidence/b2-wave-16/w16-p2-typed-coherent-rs-resident-drain.json)
passed **25,128** checks in each of two fresh mounted builds, including
`make wave16-p2-typed-coherent-rs-resident-drain`. A genuine resident PUTM
left dirty data in the real cache. A later ordered lower-sector GETS with
no directory owner returned that data only after a matching modeled
backing WRITE paid. In a separate run the matching WRITE error preserved
the dirty SRAM row and invalidated only the new directory transient before
returning NACK. The directed mounted workload was on slice 0, not the
default route or physical HBM. Generated copies are not counted as new
production lines.

The [optional local typed coherent slices](evidence/b2-wave-16/w16-p2-typed-coherent-rs-slice.json)
passed **34,760** checks in each of two fresh mounted builds, including
`make wave16-p2-typed-coherent-rs-slice`. Directed slice 0 traffic exercised
the real directory and order table, stock cache rows and modeled banked RS
memory. In the clean run, a rightful owner completed a direct WRITE after
a cache miss. In a separate run, a matching modeled WRITE error restored
the original Modified authority. A modeled READ failure invalidated the actual newly allocated
directory way without installing data. None of these checks qualifies
default routing, snoops, dirty reacquisition, the mesh, or physical HBM.

The [optional paired-sector storage profile](evidence/b2-wave-16/w16-p2-paired-sector-guarded-rs-storage.json) passed **21,766**
checks in each of two fresh builds, including the configured
`make wave16-p2-paired-sector-guarded-rs-storage` target. It couples distinct
stock cache rows to the banked modeled RS backing. An actual upper-sector
victim paid one full-strobe modeled write before replacement. Later separate
modeled reads returned the changed upper word and unchanged lower word. A matching
modeled upper read error did not install a row, and an independent upper
request on the other slice completed while the first read was held. A
separate second-write failure kept both old dirty cache rows, without
undoing the first modeled write. This is not default or upper-sector
coherent SoC support, cache recovery, or a physical memory result.

The [paired-sector residency leaf](evidence/b2-wave-16/w16-l2-sector-residency.json) passed **5,256** checks in
each of two fresh builds, including `make wave16-l2-sector-residency`. Two
distinct 64-byte sectors can share a line tag but occupy separate rows in
the existing RTL SRAM bank. An upper-only dirty victim writes back only
the upper sector. A both-dirty replacement waits for both typed write
completions. The simulated second-write failure retains both old cache rows
and dirty bits without undoing the first modeled completion. This is
isolated verification with a modeled backing responder, not mounted
upper-sector SoC support.

The [opt-in lower-sector core guard](evidence/b2-wave-16/w16-p2-single-sector-guarded-rs.json) passed **7,520**
checks in each fresh mounted build, including
`make wave16-p2-single-sector-guarded-rs`. It refused an upper-half request
before the stock cache. A request on another line, slice and stripe returned
while the local error was held, and a later lower-half cache hit returned the
original 64 bytes without another memory read. The test observed an original stock PUTM
acknowledgment but no modeled PHY WRITE. Another **3,605** checks
exercised the isolated guard, including same-line arbitration and early reply
refusal. This does not add upper-half storage or modify the default route.

The [opt-in coherent SoC and modeled HBM](evidence/b2-wave-16/w16-p2-guarded-rs-single-die.json)
passed **30,037** checks in each of two fresh builds, including the configured
`make wave16-p2-guarded-rs-single-die` target. A real cache victim caused one
full modeled WRITE; its held write receipt was separate from the original
coherence acknowledgment. The later cache refill read the changed data back.
A peer on another slice and stripe retired while the older read was held.
The tests also checked a matched modeled READ error without a successful fill
and refusal of backing work after an unsupported format declaration. This is
a single-die simulation: it leaves the default route unchanged and does not
qualify physical memory.

The [two-slice P2 response owner](evidence/b2-wave-16/w16-hbm3e-p2-response-owner.json) passed **3,702** asserted
checks in four standalone modes. A true accepted request records which slice
owns it and whether it is a read or write. Matching read results feed only the
fill output; modeled write results use a separate held receipt. The tests
covered equal numeric IDs across independent slices, later reuse at different
addresses, held results, typed no-op and error outcomes, and early or malformed
replies that cannot spend the original debt while the healthy peer continues.

A fresh generic Yosys map found 25 ports and 9,008 generic cells including
2,316 flip-flops. Its mapped register cones were disjoint across slices:
1,158 flip-flops each with no opposite-slice input dependence. These results
qualify the optional isolated owner only, not a connection to the actual
coherent SoC or physical memory, a mapped equivalence proof, or hardware
performance.

The [design](../../hw/rtl/hbm3e/P2_RESPONSE_OWNER.md) records ownership, bounded geometry and typed holds. The isolated owner adds 219 counted production RTL lines. Wave 16 remains open.

## Coherent SoC boundary

The [coherent SoC](../../hw/rtl/ucie/bridge/VX_p2_coherent_soc_top.sv) already
exposes one backing-memory request and response interface per L2 slice. The
[packed types](../../hw/rtl/ucie/VX_p2_coh_bridge_pkg.sv) specify:

| Direction | Payload |
| --- | --- |
| Request | Valid, read/write, 8-bit local transaction ID, 48-bit physical byte address, 512-bit write data, 64 byte strobes, partition ID and poison |
| Response | Valid, echoed transaction ID and address, 512-bit read data, error and poison |

Request and response each have their own ready signal. A transfer happens
only when valid and ready are both asserted; a producer must keep the payload
stable while waiting. The backing-memory adapter must track the issuing slice
with the local ID, so equal IDs from different slices do not alias. Scheduling
a DRAM command is not completion: data and status must complete on the
downstream path before a response can be returned. A poisoned or uncorrectable
read must not be reported as a successful data return. Partial writes must
preserve unselected bytes and coordinate with scrubbing.

Those are requirements for the P2-to-HBM adapter, not features verified by
the native controller bench. Each scheduler instance covers one command
domain. Modeled channel independence is not AXI data transport, physical HBM
timing, measured memory performance, or a deployed Chipkill mode.

## Verification sequence

1. **Memory primitives.** Verify legal scheduler command order under stalls
   and refresh, plus SECDED correction and detection against a reference.
2. **Native memory path.** Drive requests through the coherent boundary into
   the adapter, scheduler and a memory model. Verify data, ID routing, byte
   masks, read-after-write behavior, backpressure and error/poison delivery.
3. **Streaming clients.** Verify each decompression format independently,
   including truncation and output bounds. Verify five-dimensional address
   generation, multicast to destinations with different readiness, and one
   completion after the intended writes. Exercise compressed and uncompressed
   traffic through the integrated path.
4. **Complete scope.** Qualify multi-channel operation, the declared AXI
   interface scope, the full ECC/scrub path, all planned codecs and DXA/TMA
   integration before changing the wave status.

The [wave ledger](b2_program_ledger.json) requires warning-free Verilator
lint, a passing RTL simulator/unit suite, zero assertion failures, clean Yosys
synthesis checks, and independent RTL review. A completed checkpoint identifies
the exact source and tests it qualified; unrun gates remain open. The
[program tracker](../../ci/project/b2_program_tracker.py) counts production
and verification separately. No Wave 16 result implies FPGA measurement,
silicon measurement, physical timing closure, or foundry sign-off.
