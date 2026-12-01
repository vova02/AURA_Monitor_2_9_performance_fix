cmake_minimum_required(VERSION 3.16)
project(AuraMonitorLegacy LANGUAGES CXX)

include(CTest)
if(BUILD_TESTING)
    add_executable(legacy_core_tests tests/core_tests.cpp)
    target_compile_features(legacy_core_tests PRIVATE cxx_std_17)
    if(NOT CMAKE_CROSSCOMPILING)
        add_test(NAME legacy_core_tests COMMAND legacy_core_tests)
    endif()
endif()

if(NOT WIN32)
    return()
endif()
if(NOT MINGW OR NOT CMAKE_CXX_COMPILER_ID STREQUAL "GNU")
    message(FATAL_ERROR "Use the MSVCRT MinGW-w64 GCC Win32-thread toolchain.")
endif()

if(CMAKE_SIZEOF_VOID_P EQUAL 4)
    set(AURA_WIN_ARCH x86)
    set(AURA_WIN_VERSION 0x0501)
    set(AURA_PE_MINOR 1)
    set(AURA_CPU_FLAGS -march=i686 -mtune=generic -mno-sse -mno-sse2)
elseif(CMAKE_SIZEOF_VOID_P EQUAL 8)
    set(AURA_WIN_ARCH amd64)
    set(AURA_WIN_VERSION 0x0502)
    set(AURA_PE_MINOR 2)
    set(AURA_CPU_FLAGS -march=x86-64 -mtune=generic -mno-avx)
else()
    message(FATAL_ERROR "Expected x86 or x86-64.")
endif()

enable_language(RC)
configure_file(application.manifest.in application.manifest @ONLY)
configure_file(application.rc application-legacy.rc COPYONLY)
set(AURA_RC "${CMAKE_CURRENT_BINARY_DIR}/application-legacy.rc")
set_property(SOURCE "${AURA_RC}" APPEND PROPERTY OBJECT_DEPENDS
    "${CMAKE_CURRENT_BINARY_DIR}/application.manifest")

add_library(legacy_monitor STATIC monitor.cpp resources.cpp)
target_compile_features(legacy_monitor PUBLIC cxx_std_17)
target_compile_definitions(legacy_monitor PUBLIC
    UNICODE _UNICODE NOMINMAX WINVER=${AURA_WIN_VERSION} _WIN32_WINNT=${AURA_WIN_VERSION} PSAPI_VERSION=1)
target_link_libraries(legacy_monitor PUBLIC psapi iphlpapi powrprof)
target_compile_options(legacy_monitor PUBLIC
    $<$<COMPILE_LANGUAGE:CXX>:${AURA_CPU_FLAGS};-Wall;-Wextra;-Wpedantic>)

function(link_legacy target)
    target_link_options(${target} PRIVATE -municode -static
        -Wl,--major-os-version,5,--minor-os-version,${AURA_PE_MINOR}
        -Wl,--major-subsystem-version,5,--minor-subsystem-version,${AURA_PE_MINOR}
        -Wl,--dynamicbase,--nxcompat)
endfunction()

add_executable(AuraMonitorLegacy WIN32 main.cpp sampler.cpp "${AURA_RC}")
target_link_libraries(AuraMonitorLegacy PRIVATE legacy_monitor comctl32 gdi32)
link_legacy(AuraMonitorLegacy)

add_executable(AuraMonitorLegacy-cli cli.cpp hardware.cpp ../native/telemetry.cpp "${AURA_RC}")
target_compile_definitions(AuraMonitorLegacy-cli PRIVATE AURA_STATIC_TELEMETRY)
target_link_libraries(AuraMonitorLegacy-cli PRIVATE legacy_monitor ole32 oleaut32 wbemuuid)
link_legacy(AuraMonitorLegacy-cli)

if(BUILD_TESTING)
    target_link_options(legacy_core_tests PRIVATE -static)
    add_executable(legacy_windows_tests tests/windows_tests.cpp sampler.cpp)
    target_link_libraries(legacy_windows_tests PRIVATE legacy_monitor)
    target_link_options(legacy_windows_tests PRIVATE -static)
    if(NOT CMAKE_CROSSCOMPILING)
        add_test(NAME legacy_windows_tests COMMAND legacy_windows_tests)
    endif()
endif()
