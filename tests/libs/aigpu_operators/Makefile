# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

PROJECT := operators_device
LIB_ROOT := $(VORTEX_HOME)/sw/libs
TEST_ROOT := $(VORTEX_HOME)/tests/libs
SRC_DIR := $(TEST_ROOT)/aigpu_operators
QUANT := $(LIB_ROOT)/aigpu_quant
BLAS := $(LIB_ROOT)/aigpu_blas
DNN := $(LIB_ROOT)/aigpu_dnn
FLASH := $(LIB_ROOT)/aigpu_flash
PAGED := $(FLASH)/paged
LATENT := $(FLASH)/latent
MOE := $(LIB_ROOT)/aigpu_moe
EXPERTS := $(MOE)/experts
OPERATORS := $(BLAS)/operators
PACKED := $(BLAS)/packed
PACK_TEST := $(TEST_ROOT)/aigpu_packed
EMBED := $(DNN)/embedding
EMB_TEST := $(TEST_ROOT)/aigpu_embedding
QKV := $(DNN)/qkv
QKV_TEST := $(TEST_ROOT)/aigpu_qkv
LM := $(DNN)/lm
LM_TEST := $(TEST_ROOT)/aigpu_lm
WEIGHTS := $(BLAS)/weights
WEIGHT_IMAGE := $(addprefix $(WEIGHTS)/,image.cpp pack.cpp gptq.cpp)
BATCH := $(DNN)/batch
DNN_BRIDGES := delta conv patch pool unpool resize grid channel_norm deform roi cross recurrent ctc decode rnnt stft mel resample pcen contrast triplet soft_dtw
DNN_MODULES := causal $(DNN_BRIDGES)
DNN_COMPILED := ffn ssm causal
DNN_BATCH := $(DNN_COMPILED) $(DNN_BRIDGES)
BATCH_LIBS := $(addprefix $(DNN)/,$(DNN_BATCH))
BATCH_TESTS := $(DNN_BATCH) weights
BATCH_HOST := $(addsuffix -host,$(BATCH_TESTS))
BATCH_C := $(addsuffix -c,$(BATCH_TESTS))
COMPILED_PLANS := $(addsuffix -plan,$(DNN_COMPILED))
BRIDGE_PLANS := $(addsuffix -plan,$(DNN_BRIDGES))
ATTENTION := $(FLASH)/attention
ATTN_TEST := $(TEST_ROOT)/aigpu_attention
DELAYED := $(QUANT)/delayed
DELAY_TEST := $(TEST_ROOT)/aigpu_delayed
OPTIM := $(DNN)/optim
OPT_TEST := $(TEST_ROOT)/aigpu_optimizer
OBJECTIVES := $(DNN)/objectives
CE_TEST := $(TEST_ROOT)/aigpu_objectives
COMMON := $(BLAS)/arena.cpp $(BLAS)/engine.cpp $(BLAS)/resident_io.cpp
SRCS := $(SRC_DIR)/test_device.cpp $(COMMON)
VX_SRCS := $(FLASH)/forward_device.cpp $(FLASH)/backward_device.cpp \
           $(PAGED)/paged_device.cpp $(LATENT)/latent_device.cpp \
           $(DNN)/map_device.cpp $(MOE)/routing_device.cpp $(EXPERTS)/experts_device.cpp \
           $(DNN)/rows_device.cpp $(DNN)/classification_device.cpp $(BLAS)/linear_device.cpp \
           $(OBJECTIVES)/objective_device.cpp $(OPTIM)/optimizer_device.cpp $(DELAYED)/delayed_device.cpp \
           $(PACKED)/packed_device.cpp $(EMBED)/embedding_device.cpp $(QKV)/qkv_device.cpp \
           $(LM)/lm_device.cpp $(WEIGHTS)/weights_device.cpp $(foreach op,$(DNN_BATCH),$(DNN)/$(op)/$(op)_device.cpp)
VX_HDRS := $(wildcard $(QUANT)/*.hpp $(FLASH)/*.hpp $(PAGED)/*.hpp $(LATENT)/*.hpp) \
           $(FLASH)/attention/broadcast.hpp \
           $(wildcard $(MOE)/*.hpp) $(addprefix $(EXPERTS)/,contract.hpp expand.hpp down.hpp \
             gate_pullback.hpp input_gradient.hpp parameter_gradient.hpp) \
           $(wildcard $(DNN)/*.hpp) $(addprefix $(BLAS)/,linear.hpp structured.hpp dot.hpp) \
           $(addprefix $(OBJECTIVES)/,adjoint.hpp mass_gradient.hpp reduction.hpp samples.hpp) \
           $(addprefix $(OPTIM)/,native.h algorithm.hpp contract.hpp precision.hpp scan.hpp update.hpp) \
           $(addprefix $(DELAYED)/,native.h recipe.hpp history.hpp observe.hpp cast.hpp codec.hpp) \
           $(addprefix $(EMBED)/,native.h request.hpp index.hpp table.hpp gather.hpp gradient.hpp) \
           $(addprefix $(QKV)/,native.h geometry.hpp statistics.hpp storage.hpp position.hpp \
             projection.hpp operations.hpp) \
           $(addprefix $(LM)/,native.h shape.hpp distribution.hpp derivative.hpp layout.hpp \
             storage.hpp forward.hpp backward.hpp) $(OBJECTIVES)/native.h \
           $(addprefix $(WEIGHTS)/,native.h layout.hpp reader.hpp model.hpp product.hpp projection.hpp) \
           $(BATCH)/layout.hpp $(BATCH)/frame.hpp $(BATCH)/contract.hpp \
           $(wildcard $(DNN)/spatial/*.hpp) $(DNN)/spatial/window.h $(DNN)/spatial/sampling.h \
           $(foreach dir,$(BATCH_LIBS),$(filter-out $(dir)/runner.hpp $(dir)/launch.hpp,$(wildcard $(dir)/*.hpp))) \
           $(addsuffix /native.h,$(BATCH_LIBS)) \
           $(FLASH)/native.h $(FLASH)/attention/native.h $(PACKED)/reduction.hpp
HDRS := $(VX_HDRS) $(TEST_ROOT)/tensor_fixture.hpp $(TEST_ROOT)/check.hpp $(TEST_ROOT)/vx_fixture.hpp \
        $(wildcard $(BLAS)/*.hpp $(EXPERTS)/*.hpp $(OPERATORS)/*.hpp $(MOE)/training/*.hpp) \
        $(wildcard $(OBJECTIVES)/*.hpp $(BLAS)/ports/*.hpp $(ATTENTION)/*.hpp $(OPTIM)/*.hpp) \
        $(wildcard $(DELAYED)/*.hpp $(PACKED)/*.hpp $(EMBED)/*.hpp $(QKV)/*.hpp $(LM)/*.hpp) \
        $(wildcard $(BATCH)/*.hpp) $(foreach dir,$(BATCH_LIBS),$(wildcard $(dir)/*.hpp)) \
        $(wildcard $(WEIGHTS)/*.hpp) $(FLASH)/calls/adapter.hpp
VX_CFLAGS += -std=c++17 -I$(LIB_ROOT)
CXXFLAGS += -I$(LIB_ROOT) -I$(TEST_ROOT)
KERNEL_LIB := vortex2

include ../../regression/common.mk

NATIVE := libaigpu_flash_native$(PROJECT_SUFFIX).so
NATIVE_SRCS := $(FLASH)/native.cpp $(COMMON) $(OBJECTIVES)/launch.cpp $(ATTENTION)/launch.cpp \
               $(OPTIM)/launch.cpp $(DELAYED)/launch.cpp $(PACKED)/launch.cpp $(EMBED)/launch.cpp \
               $(QKV)/launch.cpp $(LM)/launch.cpp $(foreach op,$(DNN_COMPILED),$(DNN)/$(op)/launch.cpp) \
               $(WEIGHT_IMAGE) $(addprefix $(WEIGHTS)/,cache.cpp launch.cpp exports.cpp) \
               $(foreach op,$(DNN_MODULES),$(DNN)/$(op)/exports.cpp)
NATIVE_HEADERS := $(FLASH)/native.h $(LATENT)/native.h $(EXPERTS)/native.h \
                  $(DNN)/spatial/window.h $(DNN)/spatial/sampling.h \
                  $(MOE)/training/native.h $(OPERATORS)/native.h $(OBJECTIVES)/native.h \
                  $(ATTENTION)/native.h $(OPTIM)/native.h $(DELAYED)/native.h $(PACKED)/native.h \
                  $(WEIGHTS)/native.h $(EMBED)/native.h $(QKV)/native.h $(LM)/native.h $(addsuffix /native.h,$(BATCH_LIBS))
NATIVE_FLAGS := -fPIC -fvisibility=hidden -fvisibility-inlines-hidden -pthread \
                -DAIGPU_FLASH_ENABLE_MLA -DAIGPU_FLASH_ENABLE_MOE -DAIGPU_FLASH_ENABLE_OPERATORS \
                -DAIGPU_FLASH_ENABLE_CE -DAIGPU_FLASH_ENABLE_ATTENTION -DAIGPU_FLASH_ENABLE_OPTIM \
                -DAIGPU_FLASH_ENABLE_DELAYED -DAIGPU_FLASH_ENABLE_PACKED -DAIGPU_FLASH_ENABLE_EMBEDDING \
                -DAIGPU_FLASH_ENABLE_QKV -DAIGPU_FLASH_ENABLE_LM -DAIGPU_FLASH_ENABLE_FFN \
                -DAIGPU_FLASH_ENABLE_SSM -DAIGPU_FLASH_ENABLE_CALLS

.PHONY: operators-host objectives-host attention-host optimizer-host delayed-host packed-host
.PHONY: embedding-host qkv-host lm-host $(BATCH_HOST) native python-simx clean-operators
all: $(NATIVE)

# A newly listed translation unit can be older than an existing image.
# Rebuild both entry tables when configure refreshes the source lists.
vx_start.o $(NATIVE): Makefile

operators-host: native-c objectives-host attention-host optimizer-host delayed-host packed-host embedding-host \
                qkv-host lm-host $(BATCH_HOST)
	LD_LIBRARY_PATH=.:$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./native-c
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) python3 -B $(SRC_DIR)/test_native.py ./$(NATIVE)

test_native.o: $(SRC_DIR)/test_native.c $(NATIVE_HEADERS)
	$(CC) -std=c17 -Wall -Wextra -Werror -pedantic -I$(LIB_ROOT) -c $< -o $@

native-c: test_native.o $(NATIVE)
	$(CC) $^ -Wl,-rpath-link=$(RT_LIB_DIR) -o $@

objective-c: $(CE_TEST)/test_native.c $(NATIVE) $(NATIVE_HEADERS)
	$(CC) -std=c17 -Wall -Wextra -Werror -pedantic -I$(LIB_ROOT) $< ./$(NATIVE) \
	  -Wl,-rpath-link=$(RT_LIB_DIR) -lm -o $@

objective-math: $(CE_TEST)/test_math.cpp $(COMMON) $(HDRS) $(NATIVE_HEADERS) $(RT_LIB_DIR)/libvortex.so $(CONFIG_STAMP)
	$(CXX) $(CXXFLAGS) $< $(COMMON) $(LDFLAGS) -o $@

objectives-host: objective-c objective-math
	LD_LIBRARY_PATH=.:$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./objective-c
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./objective-math
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) python3 -B $(CE_TEST)/test_native.py ./$(NATIVE)

attention-c: $(ATTN_TEST)/test_native.c $(NATIVE) $(NATIVE_HEADERS)
	$(CC) -std=c17 -Wall -Wextra -Werror -pedantic -I$(LIB_ROOT) $< ./$(NATIVE) \
	  -Wl,-rpath-link=$(RT_LIB_DIR) -lm -o $@

attention-plan: $(ATTN_TEST)/test_plan.cpp $(NATIVE_SRCS) $(HDRS) $(NATIVE_HEADERS) $(RT_LIB_DIR)/libvortex.so $(CONFIG_STAMP)
	$(CXX) $(CXXFLAGS) $< $(COMMON) $(ATTENTION)/launch.cpp $(LDFLAGS) -o $@

attention-host: attention-c attention-plan
	LD_LIBRARY_PATH=.:$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./attention-c
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./attention-plan
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) python3 -B $(ATTN_TEST)/test_native.py ./$(NATIVE)

optimizer-c: $(OPT_TEST)/test_native.c $(NATIVE) $(NATIVE_HEADERS)
	$(CC) -std=c17 -Wall -Wextra -Werror -pedantic -I$(LIB_ROOT) $< ./$(NATIVE) \
	  -Wl,-rpath-link=$(RT_LIB_DIR) -lm -o $@

optimizer-math: $(OPT_TEST)/test_math.cpp $(NATIVE_SRCS) $(HDRS) $(NATIVE_HEADERS) \
                $(RT_LIB_DIR)/libvortex.so $(CONFIG_STAMP)
	$(CXX) $(CXXFLAGS) $< $(COMMON) $(OPTIM)/launch.cpp $(LDFLAGS) -o $@

optimizer-host: optimizer-c optimizer-math
	LD_LIBRARY_PATH=.:$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./optimizer-c
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./optimizer-math
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) python3 -B $(OPT_TEST)/test_native.py ./$(NATIVE)

delayed-c: $(DELAY_TEST)/test_native.c $(NATIVE) $(NATIVE_HEADERS)
	$(CC) -std=c17 -Wall -Wextra -Werror -pedantic -I$(LIB_ROOT) $< ./$(NATIVE) \
	  -Wl,-rpath-link=$(RT_LIB_DIR) -lm -o $@

delayed-math: $(DELAY_TEST)/test_math.cpp $(NATIVE_SRCS) $(HDRS) $(NATIVE_HEADERS) \
              $(RT_LIB_DIR)/libvortex.so $(CONFIG_STAMP)
	$(CXX) $(CXXFLAGS) $< $(COMMON) $(DELAYED)/launch.cpp $(LDFLAGS) -o $@

delayed-host: delayed-c delayed-math
	LD_LIBRARY_PATH=.:$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./delayed-c
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./delayed-math
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) python3 -B $(DELAY_TEST)/test_native.py ./$(NATIVE)

packed-c: $(PACK_TEST)/test_native.c $(NATIVE) $(NATIVE_HEADERS)
	$(CC) -std=c17 -Wall -Wextra -Werror -pedantic -I$(LIB_ROOT) $< ./$(NATIVE) \
	  -Wl,-rpath-link=$(RT_LIB_DIR) -lm -o $@

packed-plan: $(PACK_TEST)/test_plan.cpp $(NATIVE_SRCS) $(HDRS) $(NATIVE_HEADERS) \
             $(RT_LIB_DIR)/libvortex.so $(CONFIG_STAMP)
	$(CXX) $(CXXFLAGS) $< $(COMMON) $(PACKED)/launch.cpp $(LDFLAGS) -o $@

packed-host: packed-c packed-plan
	LD_LIBRARY_PATH=.:$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./packed-c
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./packed-plan
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) python3 -B $(PACK_TEST)/test_native.py ./$(NATIVE)

embedding-c: $(EMB_TEST)/test_native.c $(NATIVE) $(NATIVE_HEADERS)
	$(CC) -std=c17 -Wall -Wextra -Werror -pedantic -I$(LIB_ROOT) $< ./$(NATIVE) \
	  -Wl,-rpath-link=$(RT_LIB_DIR) -lm -o $@

embedding-plan: $(EMB_TEST)/test_plan.cpp $(NATIVE_SRCS) $(HDRS) $(NATIVE_HEADERS) \
                $(RT_LIB_DIR)/libvortex.so $(CONFIG_STAMP)
	$(CXX) $(CXXFLAGS) $< $(COMMON) $(EMBED)/launch.cpp $(LDFLAGS) -o $@

embedding-host: embedding-c embedding-plan
	LD_LIBRARY_PATH=.:$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./embedding-c
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./embedding-plan
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) python3 -B $(EMB_TEST)/test_native.py ./$(NATIVE)

qkv-c: $(QKV_TEST)/test_native.c $(NATIVE) $(NATIVE_HEADERS)
	$(CC) -std=c17 -Wall -Wextra -Werror -pedantic -I$(LIB_ROOT) $< ./$(NATIVE) \
	  -Wl,-rpath-link=$(RT_LIB_DIR) -lm -o $@

qkv-plan: $(QKV_TEST)/test_plan.cpp $(NATIVE_SRCS) $(HDRS) $(NATIVE_HEADERS) \
          $(RT_LIB_DIR)/libvortex.so $(CONFIG_STAMP)
	$(CXX) $(CXXFLAGS) $< $(COMMON) $(QKV)/launch.cpp $(LDFLAGS) -o $@

qkv-host: qkv-c qkv-plan
	LD_LIBRARY_PATH=.:$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./qkv-c
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./qkv-plan
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) python3 -B $(QKV_TEST)/test_native.py ./$(NATIVE)

lm-c: $(LM_TEST)/test_native.c $(NATIVE) $(NATIVE_HEADERS)
	$(CC) -std=c17 -Wall -Wextra -Werror -pedantic -I$(LIB_ROOT) $< ./$(NATIVE) \
	  -Wl,-rpath-link=$(RT_LIB_DIR) -lm -o $@

lm-plan: $(LM_TEST)/test_plan.cpp $(NATIVE_SRCS) $(HDRS) $(NATIVE_HEADERS) \
         $(RT_LIB_DIR)/libvortex.so $(CONFIG_STAMP)
	$(CXX) $(CXXFLAGS) $< $(COMMON) $(LM)/launch.cpp $(LDFLAGS) -o $@

lm-host: lm-c lm-plan
	LD_LIBRARY_PATH=.:$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./lm-c
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./lm-plan
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) python3 -B $(LM_TEST)/test_native.py ./$(NATIVE)

$(BATCH_C): %-c: $(TEST_ROOT)/aigpu_%/test_native.c $(NATIVE) $(NATIVE_HEADERS)
	$(CC) -std=c17 -Wall -Wextra -Werror -pedantic -I$(LIB_ROOT) $< ./$(NATIVE) \
	  -Wl,-rpath-link=$(RT_LIB_DIR) -lm -o $@

weights-plan: $(TEST_ROOT)/aigpu_weights/test_plan.cpp $(WEIGHT_IMAGE) $(COMMON) $(WEIGHTS)/launch.cpp \
              $(HDRS) $(NATIVE_HEADERS) $(RT_LIB_DIR)/libvortex.so $(CONFIG_STAMP)
	$(CXX) $(CXXFLAGS) $< $(WEIGHT_IMAGE) $(COMMON) $(WEIGHTS)/launch.cpp $(LDFLAGS) -o $@

$(BRIDGE_PLANS): %-plan: $(TEST_ROOT)/aigpu_%/test_plan.cpp $(COMMON) $(HDRS) $(NATIVE_HEADERS) \
                        $(RT_LIB_DIR)/libvortex.so $(CONFIG_STAMP)
	$(CXX) $(CXXFLAGS) $< $(COMMON) $(LDFLAGS) -o $@

$(COMPILED_PLANS): %-plan: $(TEST_ROOT)/aigpu_%/test_plan.cpp $(COMMON) $(DNN)/%/launch.cpp \
                       $(HDRS) $(NATIVE_HEADERS) $(RT_LIB_DIR)/libvortex.so $(CONFIG_STAMP)
	$(CXX) $(CXXFLAGS) $< $(COMMON) $(DNN)/$*/launch.cpp $(LDFLAGS) -o $@

$(BATCH_HOST): %-host: %-c %-plan
	LD_LIBRARY_PATH=.:$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./$*-c
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./$*-plan
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) python3 -B $(TEST_ROOT)/aigpu_$*/test_native.py ./$(NATIVE)

clean-host: clean-operators

clean-operators:
	rm -f native-c objective-c objective-math attention-c attention-plan optimizer-c optimizer-math \
	  delayed-c delayed-math packed-c packed-plan embedding-c embedding-plan qkv-c qkv-plan lm-c lm-plan \
	  $(BATCH_C) $(COMPILED_PLANS) $(BRIDGE_PLANS) weights-plan $(NATIVE)

native: $(NATIVE) kernel.vxbin

include $(SRC_DIR)/cache.mk

ifneq ($(OPERATOR_CACHE),1)
$(NATIVE): $(NATIVE_SRCS) $(NATIVE_HEADERS) $(HDRS) $(RT_LIB_DIR)/libvortex.so $(CONFIG_STAMP)
	$(CXX) $(CXXFLAGS) $(NATIVE_FLAGS) -shared -Wl,--no-undefined $(NATIVE_SRCS) $(LDFLAGS) -o $@
endif

python-simx: native runtime-simx
	LD_LIBRARY_PATH=$(VORTEX_RT_LIB):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx \
	  python3 -B $(SRC_DIR)/test_native.py ./$(NATIVE) kernel.vxbin
	LD_LIBRARY_PATH=$(VORTEX_RT_LIB):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx \
	  python3 -B $(CE_TEST)/test_native.py ./$(NATIVE) kernel.vxbin
	LD_LIBRARY_PATH=$(VORTEX_RT_LIB):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx \
	  python3 -B $(ATTN_TEST)/test_native.py ./$(NATIVE) kernel.vxbin
	LD_LIBRARY_PATH=$(VORTEX_RT_LIB):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx \
	  python3 -B $(OPT_TEST)/test_native.py ./$(NATIVE) kernel.vxbin
	LD_LIBRARY_PATH=$(VORTEX_RT_LIB):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx \
	  python3 -B $(DELAY_TEST)/test_native.py ./$(NATIVE) kernel.vxbin
	LD_LIBRARY_PATH=$(VORTEX_RT_LIB):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx \
	  python3 -B $(PACK_TEST)/test_native.py ./$(NATIVE) kernel.vxbin
	LD_LIBRARY_PATH=$(VORTEX_RT_LIB):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx \
	  python3 -B $(EMB_TEST)/test_native.py ./$(NATIVE) kernel.vxbin
	LD_LIBRARY_PATH=$(VORTEX_RT_LIB):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx \
	  python3 -B $(QKV_TEST)/test_native.py ./$(NATIVE) kernel.vxbin
	LD_LIBRARY_PATH=$(VORTEX_RT_LIB):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx \
	  python3 -B $(LM_TEST)/test_native.py ./$(NATIVE) kernel.vxbin
	@set -e; for op in $(BATCH_TESTS); do \
	  LD_LIBRARY_PATH=$(VORTEX_RT_LIB):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx \
	    python3 -B $(TEST_ROOT)/aigpu_$$op/test_native.py ./$(NATIVE) kernel.vxbin; \
	done
