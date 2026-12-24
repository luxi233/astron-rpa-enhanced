cmake_minimum_required(VERSION 3.20)
project(astron_cred_provider LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

if(WIN32)
    add_library(astron_cred_provider SHARED
        src/credential_provider.cpp
        src/astron_cred_provider.def
    )
    target_compile_definitions(astron_cred_provider PRIVATE UNICODE _UNICODE WIN32_LEAN_AND_MEAN)
    target_link_libraries(astron_cred_provider PRIVATE credui crypt32 ole32 advapi32 shlwapi uuid secur32)
else()
    message(STATUS "astron_cred_provider targets Windows LogonUI; skipping native DLL build on non-Windows host.")
endif()
