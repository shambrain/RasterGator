cmake_minimum_required(VERSION 3.20)
project(RasterGatorNative VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

# pybind11 (pip install pybind11) + Python development module headers.
# "Python" (not Python3) is pybind11's new FindPython mode and honours -DPython_EXECUTABLE.
find_package(Python 3.9 REQUIRED COMPONENTS Interpreter Development.Module)
find_package(pybind11 CONFIG REQUIRED)
find_package(Threads REQUIRED)

pybind11_add_module(_native MODULE src/rastergator_native.cpp)
target_link_libraries(_native PRIVATE Threads::Threads)
target_compile_definitions(_native PRIVATE RG_NATIVE_VERSION="${PROJECT_VERSION}")
if(MSVC)
  target_compile_options(_native PRIVATE /O2 /EHsc /utf-8 /W3)
  foreach(cfg DEBUG RELEASE RELWITHDEBINFO MINSIZEREL)
    target_compile_options(_native PRIVATE "$<$<CONFIG:${cfg}>:/O2>")
  endforeach()
  target_compile_options(_native PRIVATE "$<$<CONFIG:Debug>:/Od>")
else()
  target_compile_options(_native PRIVATE -O3 -Wall -Wextra)
endif()

# Drop the built extension straight into the Python package so `from . import _native` works.
set(RG_NATIVE_OUT "${CMAKE_CURRENT_SOURCE_DIR}/../rastergator")
foreach(cfg DEBUG RELEASE RELWITHDEBINFO MINSIZEREL)
  set_target_properties(_native PROPERTIES
    LIBRARY_OUTPUT_DIRECTORY_${cfg} "${RG_NATIVE_OUT}"
    RUNTIME_OUTPUT_DIRECTORY_${cfg} "${RG_NATIVE_OUT}"
  )
endforeach()
set_target_properties(_native PROPERTIES
  LIBRARY_OUTPUT_DIRECTORY "${RG_NATIVE_OUT}"
  RUNTIME_OUTPUT_DIRECTORY "${RG_NATIVE_OUT}"
  PREFIX ""
)
