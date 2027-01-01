# SPDX-License-Identifier: Apache-2.0
"""Local model, cache and service lifetime configuration."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from .adapters.manifest import LocalModels
from .chat import ChatTemplate
from .completions import Completions
from .dispatch import Dispatcher, DispatchLimits
from .draft_cache import DraftCursor
from .errors import InvalidModel, ResourceLimit, boolean, check, integer, state
from .geometry import Capacity, MAX_PAGES
from .latent import LatentStorage
from .model import Decoder, ModelOptions
from .moe import ExpertDecoder, ExpertOptions
from .native_attention import NativeAttention
from .native_latent import NativeLatentAttention
from .parallel import ParallelDecoder, ParallelOptions
from .parameters import SafeWeights, Storage
from .prefill import CatalogSource
from .protocol import ApiLimits, Endpoint
from .scheduler import Limits
from .tokenizer import ByteTokenizer, FastTokenizer


@dataclass(frozen=True, slots=True)
class NativeDevice:
    library: Path
    module: Path
    blocks: int = 4
    partitions: int = 1
    host_bytes: int = 1 << 28
    device_bytes: int = 1 << 28

    def __post_init__(self):
        for name in ("library", "module"):
            try:
                value = Path(getattr(self, name)).resolve(strict=True)
            except (OSError, ValueError, RuntimeError, TypeError) as exc:
                raise InvalidModel(f"invalid native {name} path") from exc
            check(value.is_file(), f"native {name} must be a regular file", InvalidModel)
            object.__setattr__(self, name, value)
        for key, hi in (("blocks", 65536), ("partitions", 1024),
                        ("host_bytes", 1 << 50), ("device_bytes", 1 << 50)):
            object.__setattr__(self, key, integer(getattr(self, key), key, 1, hi))

    def open(self, latent=False):
        implementation = NativeLatentAttention if latent else NativeAttention
        return implementation(self.library, self.module, max_blocks=self.blocks, partitions=self.partitions,
                              host_bytes=self.host_bytes, device_bytes=self.device_bytes)


@dataclass(frozen=True, slots=True)
class LocalCheckpoint:
    path: Path
    options: ModelOptions = field(default_factory=ModelOptions)
    storage: Storage = field(default_factory=Storage)
    micro_context: int | None = None
    device: NativeDevice | None = None
    experts: ExpertOptions | None = None

    def __post_init__(self):
        try:
            path = Path(self.path).resolve(strict=True)
        except (TypeError, ValueError, OSError, RuntimeError) as exc:
            raise InvalidModel("checkpoint path cannot be resolved") from exc
        check(path.is_file() or path.is_dir(), "expected a local checkpoint", InvalidModel)
        object.__setattr__(self, "path", path)
        check(isinstance(self.options, ModelOptions), "invalid decoder options")
        check(isinstance(self.storage, Storage), "invalid storage budget")
        if self.micro_context is not None:
            value = integer(self.micro_context, "micro context", 1, 1 << 30)
            object.__setattr__(self, "micro_context", value)
        check(self.device is None or isinstance(self.device, NativeDevice), "invalid device options")
        if self.experts is not None:
            check(isinstance(self.experts, ExpertOptions), "invalid expert options")
            check(self.experts.on_device == (self.device is not None),
                  "select a host expert library alone or native experts with the attention session")
            if self.device and self.experts.host_bytes is not None:
                check(self.experts.host_bytes <= self.device.host_bytes,
                      "expert budget exceeds native host staging limit")

    @property
    def directory(self):
        return self.path if self.path.is_dir() else self.path.parent

    @property
    def backend(self):
        result = "host"
        if self.device is not None:
            result = "native-mla" if self.options.latent_cache else "native-attention"
        if self.experts is not None:
            result += "+native-experts" if self.device else "+cpp-experts"
        return result

    def weights(self):
        return SafeWeights.open(self.path, storage=self.storage, micro_context=self.micro_context)

    def context(self, config):
        size = self.options.context if self.options.context is not None else config.context
        check(size <= config.context, "decoder context exceeds checkpoint limit")
        return size

    def geometry(self, config):
        opts = self.options
        return config.geometry(page_size=opts.page_size, dtype=opts.cache_dtype, latent_cache=opts.latent_cache)

    @contextmanager
    def open(self, *, factory=None):
        """The calling thread owns any attached native library and weight handles."""
        with ExitStack() as stack:
            check(factory is None or callable(factory), "expected a decoder factory")
            check(self.experts is None or factory is None, "expert execution requires its own decoder")
            backend = None
            if self.device is not None:
                backend = stack.enter_context(self.device.open(self.options.latent_cache))
            source = self.weights()
            try:
                if self.experts is None:
                    decoder = Decoder if factory is None else factory
                    instance = decoder(source, options=self.options, attention=backend)
                else:
                    instance = ExpertDecoder(source, options=self.options, attention=backend,
                                             experts=self.experts)
                model = stack.enter_context(instance)
                state(model.weights is source, "decoder factory did not consume the weight source")
            except BaseException:
                source.close()
                raise
            yield model

    def inspect(self, *, scan=False, inventory=False):
        """Validate metadata without opening any native library or allocating a KV arena."""
        boolean(scan, "scan")
        boolean(inventory, "inventory")
        with self.weights() as store:
            config = store.config
            context = self.context(config)
            geometry = self.geometry(config)
            result = {
                "model": config.as_record(), "context": context,
                "storage": asdict(self.storage), "geometry": geometry.as_record(),
                "manifest": store.manifest.as_record(), "shards": len(store.shards),
                "weight_reads": asdict(store.audit(scan=scan)), "scanned": scan,
                "max_context_pages": geometry.pages_for(context),
                "max_context_bytes": geometry.resident(geometry.pages_for(context)),
                "requested_backend": self.backend,
            }
            if config.latent is not None and config.latent.kv_rank + config.latent.rotary_width <= 65536:
                sizes = LatentStorage.measure(config, context, page_size=geometry.page_size,
                                              dtype=geometry.dtype)
                result["latent_comparison"] = sizes.as_record()
            if store.packing is not None:
                result["packing"] = {**store.packing.describe(), "projections": len(store.packed_names)}
                if inventory:
                    result["packing"]["names"] = store.packed_names
            if inventory:
                result["weights"] = [asdict(item) for item in store.inventory]
            return result


@dataclass(frozen=True, slots=True)
class TextOptions:
    tokenizer: Path | None = None
    byte_offset: int | None = None
    template: str | None = None
    text_bos: bool = False
    system: str | None = None

    def __post_init__(self):
        boolean(self.text_bos, "prepend BOS")
        if self.byte_offset is not None:
            check(self.tokenizer is None, "select either a byte alphabet or tokenizer.json")
            object.__setattr__(self, "byte_offset", integer(self.byte_offset, "byte offset", 0, 1 << 20))
        if self.template is not None:
            check(self.template in (*ChatTemplate.formats, "auto"), "unsupported chat template")
        else:
            check(self.system is None, "a default system instruction requires chat mode")

    def codec(self, checkpoint, config):
        if self.byte_offset is not None:
            special = () if config.pad is None else (config.pad,)
            return ByteTokenizer(vocab=config.vocab, offset=self.byte_offset, bos=config.bos,
                                 eos=config.eos, special=special)
        path = self.tokenizer if self.tokenizer is not None else checkpoint.directory
        return FastTokenizer.for_model(path, config)

    def chat(self, codec, config):
        if self.template is None:
            return None
        if self.template == "auto":
            return ChatTemplate.for_model(codec, config, system=self.system)
        return ChatTemplate(codec, self.template, system=self.system)


@dataclass(frozen=True, slots=True)
class CacheOptions:
    byte_limit: int = 1 << 28
    pages: int | None = None
    prefix_pages: int = 0
    guard_bytes: int = 0

    def __post_init__(self):
        object.__setattr__(self, "byte_limit", integer(self.byte_limit, "KV budget", 1))
        object.__setattr__(self, "guard_bytes", integer(self.guard_bytes, "KV guard", 0, self.byte_limit))
        object.__setattr__(self, "prefix_pages", integer(self.prefix_pages, "prefix pages", 0, MAX_PAGES))
        if self.pages is not None:
            object.__setattr__(self, "pages", integer(self.pages, "pages", 1, MAX_PAGES))

    def plan(self, geometry, context, sequences):
        count = integer(sequences, "sequence count", 1, 1 << 20)
        pages = self.pages
        if pages is None:
            available = geometry.fit(self.byte_limit - self.guard_bytes)
            desired = geometry.pages_for(context) * count + self.prefix_pages
            pages = min(MAX_PAGES, available, desired)
            check(pages > 0, "KV budget cannot fit a page", ResourceLimit)
        result = Capacity.plan(geometry, self.byte_limit, context, guard_bytes=self.guard_bytes,
                               requested=pages)
        check(self.prefix_pages <= result.pages, "prefix cache exceeds page count", ResourceLimit)
        return result


@dataclass(frozen=True, slots=True)
class DraftOptions:
    checkpoint: LocalCheckpoint
    cache_bytes: int = 1 << 28
    prefix_pages: int = 0
    seed: int = 1
    distribution_bytes: int = 1 << 26

    def __post_init__(self):
        check(isinstance(self.checkpoint, LocalCheckpoint) and self.checkpoint.device is None,
              "draft requires a separate host checkpoint")
        for name, lo, hi in (("cache_bytes", 1, 1 << 50), ("prefix_pages", 0, MAX_PAGES),
                             ("seed", 0, (1 << 64) - 1), ("distribution_bytes", 1, 1 << 50)):
            object.__setattr__(self, name, integer(getattr(self, name), name, lo, hi))

    def plan(self, target, context, config, limits):
        DraftCursor.check_pair(target, context, config, self.checkpoint.context(config))
        geometry = self.checkpoint.geometry(config)
        requested = DraftCursor.pages_for(geometry, context, self.prefix_pages)
        capacity = Capacity.plan(geometry, self.cache_bytes, context, requested=requested)
        law_bytes = limits.speculation * target.vocab * 16
        check(law_bytes <= self.distribution_bytes,
              "draft distributions exceed memory limit", ResourceLimit)
        return {"cache": asdict(capacity), "prefix_pages": self.prefix_pages,
                "distribution_bytes": law_bytes, "distribution_limit": self.distribution_bytes}

    def provider(self, stack, model, limits):
        draft = stack.enter_context(self.checkpoint.open())
        self.plan(model.config, model.context, draft.config, limits)
        cursor = stack.enter_context(DraftCursor(draft, context=model.context, prefix_pages=self.prefix_pages,
                                                 chunk=limits.prefill_chunk, byte_limit=self.cache_bytes))
        return cursor.provider(model, seed=self.seed, byte_limit=self.distribution_bytes)


@dataclass(frozen=True, slots=True)
class Deployment:
    checkpoint: LocalCheckpoint
    name: str = "aigpu"
    cache: CacheOptions = field(default_factory=CacheOptions)
    scheduler: Limits = field(default_factory=Limits)
    dispatch: DispatchLimits = field(default_factory=DispatchLimits)
    api: ApiLimits = field(default_factory=ApiLimits)
    text: TextOptions = field(default_factory=TextOptions)
    draft: DraftOptions | None = None
    audit: bool = False
    parallel: ParallelOptions | None = None
    adapter_manifest: Path | None = None
    prefix_catalog: CatalogSource | None = None

    def __post_init__(self):
        for name, required in (("checkpoint", LocalCheckpoint), ("cache", CacheOptions),
                               ("scheduler", Limits), ("dispatch", DispatchLimits), ("api", ApiLimits),
                               ("text", TextOptions)):
            check(isinstance(getattr(self, name), required), f"invalid {name} configuration")
        boolean(self.audit, "audit")
        check(self.parallel is None or isinstance(self.parallel, ParallelOptions), "invalid parallel plan")
        check(self.parallel is None or self.checkpoint.experts is None,
              "the parallel decoder owns its expert exchange")
        if self.adapter_manifest is not None:
            check(isinstance(self.adapter_manifest, (str, Path)), "expected a local adapter manifest")
            object.__setattr__(self, "adapter_manifest", Path(self.adapter_manifest))
            check(self.parallel is None and self.checkpoint.experts is None,
                  "adapter routing requires the local decoder")
        if self.prefix_catalog is not None:
            check(isinstance(self.prefix_catalog, CatalogSource), "expected a catalog source")
            check(self.parallel is None and self.checkpoint.experts is None,
                  "prefix catalog requires a local decoder")
        if self.draft is not None:
            check(isinstance(self.draft, DraftOptions) and self.scheduler.speculation > 0,
                  "a draft checkpoint requires a positive proposal limit")
        check(self.scheduler.token_budget <= self.checkpoint.options.max_batch_tokens,
              "scheduler budget exceeds decoder token limit")

    def capacity(self, config):
        size = self.checkpoint.context(config)
        geometry = self.checkpoint.geometry(config)
        check(self.scheduler.logit_bytes >= 8 * config.vocab,
              "logit budget cannot contain one row", ResourceLimit)
        check(self.checkpoint.storage.output_bytes >= 4 * max(config.vocab, config.hidden),
              "insufficient budget for one decoder output", ResourceLimit)
        return self.cache.plan(geometry, size, self.scheduler.max_sequences)

    def endpoint(self, config, *, models=None):
        codec = self.text.codec(self.checkpoint, config)
        chat = self.text.chat(codec, config)
        # Align the public choice limit with the atomic group and admission caps.
        choices = min(self.dispatch.group_size, self.dispatch.max_requests,
                      self.api.choices, self.scheduler.max_waiting)
        limits = replace(self.api, choices=choices)
        return Endpoint(self.name, codec, self.checkpoint.context(config), chat=chat,
                        bos=self.text.text_bos, limits=limits, models=models)

    def describe(self):
        with self.checkpoint.weights() as store:
            capacity = self.capacity(store.config)
            endpoint = self.endpoint(store.config)
            plan = None
            if self.draft:
                with self.draft.checkpoint.weights() as draft:
                    plan = self.draft.plan(store.config, endpoint.context, draft.config, self.scheduler)
            placement = None
            experts = None
            if self.checkpoint.experts:
                target = self.checkpoint
                limit = target.device.host_bytes if target.device else None
                experts = target.experts.describe(store.config, target.options, target.storage,
                                                  host_limit=limit)
            if self.parallel is not None:
                assignment = self.parallel.place(store.config, capacity.geometry, capacity.pages,
                                                 inventory=store.inventory,
                                                 latent_cache=self.checkpoint.options.latent_cache)
                placement = {"layout": assignment.as_record(), "microbatches": self.parallel.microbatches,
                             "transport": asdict(self.parallel.transport)}
            details = {"model": endpoint.describe(), "tokenizer": endpoint.codec.describe(),
                       "chat_template": endpoint.chat.name if endpoint.chat else None,
                       "cache": asdict(capacity), "prefix_pages": self.cache.prefix_pages,
                       "scheduler": asdict(self.scheduler), "dispatch": asdict(self.dispatch),
                       "limits": asdict(endpoint.limits), "backend": self.checkpoint.backend,
                       "draft": plan, "parallel": placement, "experts": experts}
            if self.adapter_manifest is not None:
                with LocalModels(self.adapter_manifest, self.name, store.config) as models:
                    details["adapters"] = models.summary()
            if self.prefix_catalog is not None:
                catalog = self.prefix_catalog.load()
                check(catalog.vocab == store.config.vocab, "prefix vocabulary differs", InvalidModel)
                details["prefix_catalog"] = {
                    **catalog.summary(), "minimum_saving": self.prefix_catalog.minimum_saving,
                    "model_identity_checked": False,
                }
            return details

    def _make_decoder(self, source, *, options, attention):
        cap = self.capacity(source.config)
        return ParallelDecoder(source, options=options, parallel=self.parallel,
                               pages=cap.pages, attention=attention)

    @contextmanager
    def engine(self, *, transfers=None):
        with self.runtime(transfers=transfers) as (engine, _):
            yield engine

    @contextmanager
    def decoder(self):
        """Open a decoder and its matching catalog without allocating a KV arena."""
        with ExitStack() as stack:
            factory = self._make_decoder if self.parallel is not None else None
            model = stack.enter_context(self.checkpoint.open(factory=factory))
            models = None
            if self.adapter_manifest is not None:
                models = stack.enter_context(LocalModels(self.adapter_manifest, self.name, model.config))
            yield model, models

    @contextmanager
    def runtime(self, *, transfers=None):
        """Open one engine. Pass TransferLimits to enable local prefix imports."""
        catalog = None
        saving = 1
        if self.prefix_catalog is not None:
            from .kv_io import TransferLimits
            if transfers is None:
                transfers = TransferLimits()
            catalog = self.prefix_catalog.load(transfers=transfers)
            saving = self.prefix_catalog.minimum_saving
        if transfers is not None:
            from .kv_io import TransferLimits
            from .prefill import Receiver
            check(isinstance(transfers, TransferLimits), "expected transfer limits")
            check(self.parallel is None and self.checkpoint.experts is None,
                  "prefix transfer requires the local decoder")
        with ExitStack() as stack:
            model, models = stack.enter_context(self.decoder())
            cap = self.capacity(model.config)
            draft = self.draft.provider(stack, model, self.scheduler) if self.draft else None
            receiver = None
            if transfers is not None:
                receiver = Receiver(model, limits=transfers, catalog=catalog, minimum_saving=saving)
            engine = stack.enter_context(model.engine(
                pages=cap.pages, prefix_pages=self.cache.prefix_pages, limits=self.scheduler,
                byte_limit=cap.resident_bytes, drafter=draft, audit=self.audit,
                receiver=receiver,
                queue_tokens=self.dispatch.prompt_tokens, adapters=models.bank if models else None))
            yield engine, models

    @contextmanager
    def serve(self, *, transfers=None):
        # Acquire configuration from the worker's actual model instance.
        # The endpoint only needs the immutable configuration and tokenizer.
        configs = []

        @contextmanager
        def factory():
            with self.runtime(transfers=transfers) as (engine, models):
                configs.append((engine.model.config, models))
                yield engine

        with Dispatcher(factory, limits=self.dispatch) as dispatcher:
            state(len(configs) == 1, "model failed to initialize")
            config, models = configs[0]
            yield Completions(self.endpoint(config, models=models), dispatcher)
