# SPDX-FileCopyrightText: 2026 miaow <guoyr_2013@hotmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later

# Kbuild-style build output: "  CC      kernel/main.o". Include before project().

set(BUILD_OUTPUT_LAUNCHER
    "sh \"${CMAKE_CURRENT_LIST_DIR}/build-output.sh\" \"${CMAKE_SOURCE_DIR}\" \"${CMAKE_BINARY_DIR}\"")
foreach(RULE COMPILE LINK CUSTOM)
    set_property(GLOBAL PROPERTY RULE_LAUNCH_${RULE} "${BUILD_OUTPUT_LAUNCHER}")
endforeach()

set(CMAKE_RULE_MESSAGES OFF)
set(CMAKE_TARGET_MESSAGES OFF)
