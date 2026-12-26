cmake_minimum_required(VERSION 3.20)
project(@{pkg} C)
set(CMAKE_C_STANDARD 17)
set(CMAKE_C_STANDARD_REQUIRED ON)
add_compile_options(-Wall -Wextra -Werror)

add_library(@{pkg} src/about.c)
target_include_directories(@{pkg} PUBLIC include)

enable_testing()
add_executable(test_about tests/test_about.c)
target_link_libraries(test_about PRIVATE @{pkg})
add_test(NAME about COMMAND test_about)
