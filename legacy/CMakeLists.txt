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
if(NOT MINGW OR NOT CMAKE_SIZEOF_VOID_P EQUAL 4)
    message(FATAL_ERROR "Use the 32-bit MSVCRT MinGW-w64 toolchain (i686-w64-mingw32).")
endif()

enable_language(RC)
add_library(legacy_monitor STATIC monitor.cpp)
target_compile_features(legacy_monitor PUBLIC cxx_std_17)
target_compile_definitions(legacy_monitor PUBLIC
    UNICODE _UNICODE NOMINMAX WINVER=0x0501 _WIN32_WINNT=0x0501 PSAPI_VERSION=1)
target_link_libraries(legacy_monitor PUBLIC psapi)
target_compile_options(legacy_monitor PRIVATE -Wall -Wextra -Wpedantic)

add_executable(AuraMonitorLegacy WIN32 main.cpp application.rc)
set_property(SOURCE application.rc APPEND PROPERTY OBJECT_DEPENDS
    "${CMAKE_CURRENT_SOURCE_DIR}/application.manifest")
target_link_libraries(AuraMonitorLegacy PRIVATE legacy_monitor comctl32 gdi32)
target_compile_options(AuraMonitorLegacy PRIVATE -Wall -Wextra -Wpedantic)
target_link_options(AuraMonitorLegacy PRIVATE -municode -static
    -Wl,--major-os-version,5,--minor-os-version,1
    -Wl,--major-subsystem-version,5,--minor-subsystem-version,1
    -Wl,--dynamicbase,--nxcompat)

if(BUILD_TESTING)
    target_link_options(legacy_core_tests PRIVATE -static)
    add_executable(legacy_windows_tests tests/windows_tests.cpp)
    target_link_libraries(legacy_windows_tests PRIVATE legacy_monitor)
    target_link_options(legacy_windows_tests PRIVATE -static)
    if(NOT CMAKE_CROSSCOMPILING)
        add_test(NAME legacy_windows_tests COMMAND legacy_windows_tests)
    endif()
endif()
