# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/tests/unittest/fedp_zero
FLAGS := -std=c++17 -O1 -g -Wall -Wextra -Werror -fsanitize=undefined
FLAGS += -fno-sanitize-recover=all -I$(SW_COMMON_DIR)

.PHONY: all run clean
all: fedp_zero

fedp_zero: $(SRC)/main.cpp $(SW_COMMON_DIR)/fedp.h Makefile
	$(CXX) $(FLAGS) $< -o $@

run: all
	./fedp_zero

clean:
	rm -f fedp_zero
