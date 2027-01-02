// Compile-only target ABI measurements. This object is never linked/flashed.
#include <cstdint>
#include "radio.h"
#include "controllers/genericcontroller.h"
#include "controllers/esbcontroller.h"

extern "C" __attribute__((used, section(".dkit_layout"))) const uint32_t dkit_layout[] = {
    sizeof(RadioState), sizeof(Radio), sizeof(GenericController), sizeof(ESBController),
    alignof(GenericController), alignof(ESBController)
};
