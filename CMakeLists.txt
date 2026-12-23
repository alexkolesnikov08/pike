cmake_minimum_required(VERSION 3.20)

project(pike VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Тип сборки" FORCE)
endif()

option(PIKE_SANITIZE "Собрать с ASan/UBSan" OFF)
option(PIKE_VERIFY "Проверять инварианты после каждого хода" OFF)
option(PIKE_FUZZ "Собрать libFuzzer-цели (Clang, вне CI)" OFF)

find_package(Threads REQUIRED)

add_library(pike_core STATIC
    src/bitboard.cpp
    src/zobrist.cpp
    src/position.cpp
    src/movegen.cpp
    src/perft.cpp
    src/syzygy.cpp
    src/network.cpp
    src/eval.cpp
    src/see.cpp
    src/movepicker.cpp
    src/search.cpp
    src/tt.cpp
)
target_include_directories(pike_core PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/src)
target_link_libraries(pike_core PUBLIC Threads::Threads)

add_executable(pike
    src/main.cpp
    src/uci.cpp
)
target_link_libraries(pike PRIVATE pike_core)

if(MSVC)
    target_compile_options(pike_core PRIVATE /W4 /utf-8)
    target_compile_options(pike PRIVATE /W4 /utf-8)
else()
    target_compile_options(pike_core PRIVATE
        -Wall -Wextra -Wpedantic -Wshadow -Wconversion -Wsign-conversion
        -Wold-style-cast -Wnon-virtual-dtor -Woverloaded-virtual
    )
    target_compile_options(pike PRIVATE
        -Wall -Wextra -Wpedantic -Wshadow -Wconversion -Wsign-conversion
        -Wold-style-cast -Wnon-virtual-dtor -Woverloaded-virtual
    )
endif()

if(PIKE_VERIFY)
    target_compile_definitions(pike_core PRIVATE PIKE_VERIFY=1)
endif()

if(PIKE_SANITIZE)
    if(MSVC)
        message(FATAL_ERROR "PIKE_SANITIZE поддерживается только для clang/gcc")
    endif()
    target_compile_options(pike_core PUBLIC -fsanitize=address,undefined -fno-omit-frame-pointer)
    target_compile_options(pike PUBLIC -fsanitize=address,undefined -fno-omit-frame-pointer)
    target_link_options(pike_core PUBLIC -fsanitize=address,undefined)
    target_link_options(pike PUBLIC -fsanitize=address,undefined)
endif()

if(PIKE_FUZZ)
    if(MSVC OR NOT CMAKE_CXX_COMPILER_ID MATCHES "Clang")
        message(FATAL_ERROR "PIKE_FUZZ требует Clang с libFuzzer (например, Homebrew llvm)")
    endif()
    target_compile_options(pike_core PRIVATE -fsanitize=fuzzer-no-link)
    target_compile_options(pike_core PUBLIC
        -fsanitize=address,undefined -fno-omit-frame-pointer -g
    )
    target_link_options(pike_core PUBLIC -fsanitize=address,undefined)
    foreach(fuzz_target IN ITEMS pike_fuzz_fen pike_fuzz_uci)
        if(fuzz_target STREQUAL "pike_fuzz_fen")
            add_executable(${fuzz_target} fuzz/fen_fuzz.cpp)
        else()
            add_executable(${fuzz_target} fuzz/uci_fuzz.cpp src/uci.cpp)
        endif()
        target_link_libraries(${fuzz_target} PRIVATE pike_core)
        target_compile_options(${fuzz_target} PRIVATE
            -fsanitize=fuzzer,address,undefined -fno-omit-frame-pointer -g
        )
        target_link_options(${fuzz_target} PRIVATE -fsanitize=fuzzer,address,undefined)
    endforeach()
endif()

include(CTest)
if(BUILD_TESTING)
    add_executable(pike_tests tests/test_main.cpp src/uci.cpp)
    target_link_libraries(pike_tests PRIVATE pike_core)
    target_compile_definitions(pike_tests PRIVATE
        PIKE_TEST_FIXTURE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/tests/fixtures/syzygy"
        PIKE_NETWORK_FIXTURE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/tests/fixtures/network"
    )
    add_executable(pike_network_eval tests/network_eval.cpp)
    target_link_libraries(pike_network_eval PRIVATE pike_core)
    add_test(NAME unit COMMAND pike_tests)
    add_test(NAME perft_quick COMMAND pike_tests --quick)
    add_test(NAME perft_full COMMAND pike_tests --full)
    set_tests_properties(perft_full PROPERTIES LABELS slow TIMEOUT 900)
    set_tests_properties(unit perft_quick PROPERTIES TIMEOUT 120)

    find_package(Python3 COMPONENTS Interpreter REQUIRED)
    add_test(NAME uci_smoke
        COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/tests/uci_smoke.py
                $<TARGET_FILE:pike>)
    set_tests_properties(uci_smoke PROPERTIES TIMEOUT 300)
    add_test(NAME measure_smoke
        COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/tests/measure_smoke.py)
    add_test(NAME ladder_smoke
        COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/tests/ladder_smoke.py)
    add_test(NAME tactics_smoke
        COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/tests/tactics_smoke.py)
    add_test(NAME referee_smoke
        COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/tests/referee_smoke.py)
    add_test(NAME validate_bench_smoke
        COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/tests/validate_bench_smoke.py)
    add_test(NAME common_smoke
        COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/tests/common_smoke.py)
    # Внешний таймаут обязан превышать внутренний timeout=180 в
    # tools/validate_bench.py: иначе CTest убьёт тест раньше, чем сработает
    # обработчик TimeoutExpired (нет validation.md/return 2), и не останется
    # запаса на остальные сценарии после smoke. 300 = 180 внутренний + 120 запас.
    set_tests_properties(measure_smoke ladder_smoke tactics_smoke referee_smoke
        validate_bench_smoke common_smoke PROPERTIES TIMEOUT 300)
endif()
