// Camera-facing smoke proxy: soft radial boundary and a low-frequency density pattern.
VARYING vec2 smokeUv;
void MAIN() {
    vec2 p = smokeUv * 2.0 - 1.0;
    float r = length(p);
    float density = 1.0 - smoothstep(0.15, 1.0, r);
    float mottling = 0.88 + 0.12 * sin(12.0 * p.x + 3.0 * p.y) * cos(9.0 * p.y - 4.0 * p.x);
    FRAGCOLOR = vec4(0.67, 0.69, 0.72, 0.68 * density * mottling * replayStrength);
}
