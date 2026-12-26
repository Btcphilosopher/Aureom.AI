cmake_minimum_required(VERSION 3.20)
project(@{pkg} CXX)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
add_compile_options(-Wall -Wextra -Werror)

add_library(@{pkg} src/about.cpp)
target_include_directories(@{pkg} PUBLIC include)

enable_testing()
add_executable(test_about tests/test_about.cpp)
target_link_libraries(test_about PRIVATE @{pkg})
add_test(NAME about COMMAND test_about)
