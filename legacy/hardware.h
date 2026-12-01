#pragma once

#include <iosfwd>

namespace aura {

// On-demand local driver/provider queries. The GUI never calls these probes.
void print_hardware(std::wostream& output);

}  // namespace aura
