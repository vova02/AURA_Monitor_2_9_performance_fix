cmake_minimum_required(VERSION 3.16)
project(aura_native LANGUAGES CXX)

add_library(aura_native SHARED telemetry.cpp)
target_compile_features(aura_native PRIVATE cxx_std_17)
target_link_libraries(aura_native PRIVATE ${CMAKE_DL_LIBS})
