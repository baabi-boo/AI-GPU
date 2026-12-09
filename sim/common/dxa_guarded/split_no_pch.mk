# SPDX-License-Identifier: Apache-2.0
# Preserve generated split compilation, without a binary precompiled header.
$(VK_OBJS_FAST): private P114_OPT = $(OPT_FAST)
$(VK_OBJS_SLOW): private P114_OPT = $(OPT_SLOW)
$(VK_GLOBAL_OBJS): private P114_OPT = $(OPT_GLOBAL)
$(VK_OBJS_FAST) $(VK_OBJS_SLOW) $(VK_GLOBAL_OBJS): %.o: %.cpp
	$(CXX) $(P114_OPT) $(CXXFLAGS) $(CPPFLAGS) -MF $(@:.o=.d) -MT $@ -c -o $@ $<
