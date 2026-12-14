void MAIN()
{
    BASE_COLOR = sensorColor;
    ROUGHNESS = sensorRoughness;
    SPECULAR_AMOUNT = sensorSpecular;

    // Match the shared material's world-space facet orientation.
    vec3 facet = cross(dFdx(VAR_WORLD_POSITION), dFdy(VAR_WORLD_POSITION));
    float magnitude2 = dot(facet, facet);
    if (magnitude2 > 0.0) {
        facet *= inversesqrt(magnitude2);
        NORMAL = dot(facet, NORMAL) < 0.0 ? -facet : facet;
    }
}
