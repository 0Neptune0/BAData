void MAIN()
{
    vec3 base = sensorColor.rgb;
    vec3 geometric = cross(dFdx(VAR_WORLD_POSITION), dFdy(VAR_WORLD_POSITION));
    float area2 = dot(geometric, geometric);
    vec3 faceNormal = area2 > 0.0 ? geometric * inversesqrt(area2) : normalize(NORMAL);
    if (dot(faceNormal, NORMAL) < 0.0)
        faceNormal = -faceNormal;

    vec3 lightDirection = normalize(vec3(-0.34, 0.82, 0.46));
    float diffuse = max(dot(faceNormal, lightDirection), 0.0);
    float band = diffuse < 0.20 ? 0.76 : diffuse < 0.48 ? 0.91 : diffuse < 0.76 ? 1.04 : 1.13;
    vec3 color = base * band;

    // A restrained one-pixel contour cue makes planar changes legible at replay scale.
    float edge = min(min(gl_FragCoord.x - floor(gl_FragCoord.x),
                         1.0 - (gl_FragCoord.x - floor(gl_FragCoord.x))),
                     min(gl_FragCoord.y - floor(gl_FragCoord.y),
                         1.0 - (gl_FragCoord.y - floor(gl_FragCoord.y))));
    float contour = 1.0 - smoothstep(0.0, 0.11, edge);
    color *= 1.0 - contour * 0.08;
    BASE_COLOR = vec4(color, sensorColor.a);
    ROUGHNESS = 1.0;
    SPECULAR_AMOUNT = 0.0;
    NORMAL = faceNormal;
}
