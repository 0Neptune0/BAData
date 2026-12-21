void MAIN()
{
    BASE_COLOR = sensorColor;
    if (elevationTint) {
        float h = clamp((VAR_WORLD_POSITION.y - elevationRange.x) / elevationRange.y, 0.0, 1.0);
        BASE_COLOR.rgb = mix(vec3(0.05, 0.17, 0.25), vec3(0.19, 0.46, 0.30), min(1.0, h * 2.0));
        BASE_COLOR.rgb = mix(BASE_COLOR.rgb, vec3(0.95, 0.72, 0.32), max(0.0, h * 2.0 - 1.0));
    }
    if (useForestMask) {
        // Qt ground is centered at (4500,4500) with Unity world Z reflected.
        // Footprint is half-open: each texel spans one native 3 m square.
        vec2 worldUV = vec2(VAR_WORLD_POSITION.x + 4500.0,
                            4500.0 - VAR_WORLD_POSITION.z) / forestFootprint;
        vec2 imageUV = vec2(worldUV.x, 1.0 - worldUV.y);
        float coverage = texture(forestCoverage, imageUV).r;
        if (all(greaterThanEqual(worldUV, vec2(0.0))) && all(lessThan(worldUV, vec2(1.0))))
            BASE_COLOR.rgb = mix(BASE_COLOR.rgb, forestColor.rgb, coverage * 0.70);
    }
    if (terrainGridStrength > 0.0) {
        // Keep lines aligned at tile seams and painted on the existing ground
        // triangles, without another surface competing for depth or picking.
        vec2 cells = VAR_WORLD_POSITION.xz / 500.0;
        vec2 footprint = max(fwidth(cells), vec2(0.00001));
        vec2 distanceToLine = abs(fract(cells + 0.5) - 0.5);
        vec2 coverage = 1.0 - smoothstep(vec2(0.0), footprint * 1.35, distanceToLine);
        // Fade between undersampled cells rather than showing distant moire.
        float density = 1.0 - smoothstep(0.08, 0.3, max(footprint.x, footprint.y));
        float line = max(coverage.x, coverage.y) * density * terrainGridStrength;
        BASE_COLOR.rgb = mix(BASE_COLOR.rgb, vec3(0.27, 0.32, 0.36), line);
    }
    ROUGHNESS = sensorRoughness;
    SPECULAR_AMOUNT = sensorSpecular;

    // World-space derivatives include instance transforms and nonuniform scale.
    // Orient the geometric normal to the material's existing face convention.
    vec3 facet = cross(dFdx(VAR_WORLD_POSITION), dFdy(VAR_WORLD_POSITION));
    float magnitude2 = dot(facet, facet);
    if (magnitude2 > 0.0) {
        facet *= inversesqrt(magnitude2);
        NORMAL = dot(facet, NORMAL) < 0.0 ? -facet : facet;
    }
}
