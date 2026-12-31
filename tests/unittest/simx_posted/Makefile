# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/tests/unittest/simx_posted
RT_LIB_DIR ?= $(ROOT_DIR)/sw/runtime
FLAGS := -std=c++17 -O1 -g -Wall -Wextra -Werror -fno-omit-frame-pointer
FLAGS += -fsanitize=address,undefined -fno-sanitize-recover=all
FLAGS += -I$(VORTEX_HOME)/sw/runtime/include

.PHONY: all run clean
all: simx_posted

simx_posted: $(SRC)/main.cpp $(VORTEX_HOME)/sw/runtime/include/vortex2.h Makefile
	$(CXX) $(FLAGS) $< -L$(RT_LIB_DIR) -lvortex -o $@

# Use the internal bank model to isolate simulator ownership from Ramulator.
# A fresh driver initialization posts writes before any application launch.
run: all
	@test -f $(RT_LIB_DIR)/libvortex-simx.so
	@test -f $(RT_LIB_DIR)/libsimx.so
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx \
	  VORTEX_DRAM_MODEL=bank ASAN_OPTIONS=detect_leaks=1 ./simx_posted

clean:
	rm -f simx_posted
