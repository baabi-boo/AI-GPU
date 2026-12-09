// SPDX-License-Identifier: Apache-2.0
#include "dxa_payload_image.h"

#include <exception>
#include <iostream>

int main(int argc, char* argv[]) {
    try {
        return vortex::dxa::payload_image::run(argc, argv, std::cout, std::cerr);
    } catch (const std::exception& e) {
        std::cerr << "dxa-payload-image: " << e.what() << '\n';
        return 3;
    }
}
