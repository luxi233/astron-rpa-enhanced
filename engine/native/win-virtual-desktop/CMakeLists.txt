cmake_minimum_required(VERSION 3.20)
project(astron_pip_host LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

if(WIN32)
    add_executable(astron_pip_host WIN32 src/child_session_host.cpp)
    target_compile_definitions(astron_pip_host PRIVATE UNICODE _UNICODE WIN32_LEAN_AND_MEAN)
    target_link_libraries(astron_pip_host PRIVATE wtsapi32 userenv ole32 oleaut32 advapi32 user32 gdi32 shell32)
else()
    message(STATUS "astron_pip_host targets Windows 10/11 Pro/Enterprise; skipping native build on non-Windows host.")
endif()
