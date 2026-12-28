// REDPOINT's bridge-location conversion, shared with the native math regression test.
#pragma once
#include <cmath>
namespace RedpointGeoMath
{
struct LLH { double Longitude, Latitude, Height; };
inline LLH Position(double Lat, double Lon, double Height, double North, double East, double Down)
{
    constexpr double Pi = 3.14159265358979323846;
    return {Lon + East / (111319.5 * std::cos(Lat * Pi / 180.0)),
            Lat + North / 111319.5, Height - Down};
}
inline double EastSouthUpYaw(double HeadingDegrees) { return HeadingDegrees - 90.0; }
}
