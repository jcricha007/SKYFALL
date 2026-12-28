#pragma once
#include <algorithm>
#include <cmath>

// Decorative renderer budget only. Never used by a flight/atmosphere model.
namespace RedpointWeatherMath
{
    // Integral of a disclosed synthetic eight-second gust cycle. SI or cm units
    // must be consistent; this is visual advection, never a physical wind field.
    inline double GustDistance(double Seconds, double ExtraSpeed)
    {
        constexpr double Omega = 6.283185307179586 / 8.0;
        return ExtraSpeed * (Seconds * .5 - std::sin(Seconds * Omega) / (2 * Omega));
    }
    inline double GustSpeed(double Seconds, double ExtraSpeed)
    {
        return ExtraSpeed * (.5 - .5 * std::cos(Seconds * 6.283185307179586 / 8.0));
    }
    inline double Wrap(double Position, double Width)
    {
        return Position - Width * std::floor((Position + Width * .5) / Width);
    }
    inline bool Valid(double Value, double Maximum)
    {
        return std::isfinite(Value) && Value >= 0 && Value <= Maximum;
    }
    inline int Count(double Value, double Multiplier, int Maximum)
    {
        // Fail closed even if called independently of the scene validator.
        if (!Valid(Value, 1000) || Value == 0) return 0;
        return static_cast<int>(std::min(static_cast<double>(Maximum), std::ceil(Value * Multiplier)));
    }
    inline int RainCount(double Millimetres) { return Count(Millimetres, 24, 256); }
    inline int SnowCount(double Centimetres) { return Count(Centimetres, 32, 128); }
    inline int CloudCount(double Percent) { return Valid(Percent, 100) ? Count(Percent, .12, 12) : 0; }
    inline double FogDensity(double VisibilityMetres)
    {
        if (!Valid(VisibilityMetres, 1000000)) return 0;
        return std::min(20.0 / std::max(VisibilityMetres, 50.0), .2);
    }
}
