#include "about.hpp"
#include <iostream>

int main() {
    if (about() != "@{dist} 0.1.0") {
        std::cerr << __FILE__ << ":" << __LINE__ << ": unexpected about(): " << about() << "\n";
        return 1;
    }
}
