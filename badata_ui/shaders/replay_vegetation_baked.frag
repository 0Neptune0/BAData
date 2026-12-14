// Candidate only: requires the baked geometry's face tangent and binormal.
void MAIN()
{
    BASE_COLOR = sensorColor;
    ROUGHNESS = sensorRoughness;
    SPECULAR_AMOUNT = sensorSpecular;

    // Qt transforms these face directions by the instance's linear matrix.
    // Their cross gives the face-normal axis even at nonuniform scales.
    vec3 facet = cross(VAR_WORLD_TANGENT, VAR_WORLD_BINORMAL);
    float magnitude2 = dot(facet, facet);
    if (magnitude2 > 0.0) {
        facet *= inversesqrt(magnitude2);
        // Keep Qt's authored-normal orientation, including its back-face adjustment.
        NORMAL = dot(facet, NORMAL) < 0.0 ? -facet : facet;
    }
}
