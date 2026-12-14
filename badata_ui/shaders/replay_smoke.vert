VARYING vec2 smokeUv;
void MAIN() {
    smokeUv = UV0;
    POSITION = MODELVIEWPROJECTION_MATRIX * vec4(VERTEX, 1.0);
}
