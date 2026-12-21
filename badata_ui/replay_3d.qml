import QtQuick
import QtQuick3D

Rectangle {
    id: root
    color: "#08090d"
    // Calibrated through Quick 3D's color pipeline against the reference's
    // dark blue-gray background, rather than copying its display RGB directly.
    readonly property color sensorClearColor: "#0d0e11"
    required property var viewportLabels  // Supplied by Replay3DView via BAData's i18n.
    property var terrain: []
    property var mergedBuildingDraws: ({})
    property var mergedGarrisonDraws: ({})
    property url forestMaskSource
    property vector2d forestMaskFootprint: Qt.vector2d(9000, 9000)
    property bool forestMaskEnabled: false
    property var objectiveMarkers: []
    property var objectiveBorders: []
    property var units: []
    property var unitThumbnails: []
    property var selectedUnitTrail: []
    property var projectiles: []
    property var smokeClouds: []
    property var destructionMarkers: []
    property var projectileTrails: []
    property var projectileTerminalTrails: []
    property var terminalAoERings: []
    property var terminalAoEGeometry: null
    property bool showTerminalAoE: true
    property var shotPreviews: []
    property var staticModels: []
    property var buildingBatches: []
    property var vegetationBatches: []
    signal unitPicked(string netId)
    signal unitFollowRequested(string netId)
    signal cameraReleased()
    property int buildingCameraEditDepth: 0
    property string selectedUnitNetId: ""
    property string priorityLabel: ""
    property string followLabel: ""
    property bool detailOverride: false
    property bool tacticalPick: false
    property bool tacticalHeight: false
    property var tacticalLines: []
    signal groundPicked(real x, real z)
    signal groundMissed()
    function hoverUnitAt(x: real, y: real): string {
        return thumbnailLayer.thumbnailAt(x, y) || mouseSurface.unitAt(x, y)
    }
    property bool showUnitThumbnails: true
    property var unitThumbnailSources: ({})
    property bool showCameraOverlay: true
    property int replayMsaaSamples: 4
    property int replayRenderPercent: 100
    property bool showNominalWater: false
    property bool showVegetationPreview: false
    // Private diagnostic handoff; unset during ordinary replay.
    property bool nearSlabProven: false
    property vector3d homeTarget: Qt.vector3d(0, 130, 0)
    property vector3d target: homeTarget
    property vector3d groundHalfExtent: Qt.vector3d(0, 0, 0)
    readonly property real homeDistance: {
        if (width < 1 || height < 1)
            return 10800
        const tangent = Math.tan(51 * Math.PI / 360) * 0.90
        const angle = 58 * Math.PI / 180
        const vertical = groundHalfExtent.y * Math.cos(angle) + groundHalfExtent.z * Math.sin(angle)
        const depth = groundHalfExtent.y * Math.sin(angle) + groundHalfExtent.z * Math.cos(angle)
        return Math.max(10800, depth + Math.max(vertical, groundHalfExtent.x * height / width) / tangent)
    }
    property real distance: homeDistance
    property real bearing: 0
    property real pitch: -58
    readonly property vector3d vegetationCameraPosition: sensorCamera.scenePosition
    readonly property vector3d vegetationCameraForward: sensorCamera.forward
    readonly property vector3d vegetationCameraRight: sensorCamera.right
    readonly property vector3d vegetationCameraUp: sensorCamera.up
    readonly property real vegetationCameraFov: sensorCamera.fieldOfView
    readonly property real vegetationCameraFar: sensorCamera.clipFar
    readonly property int cameraBearing: ((Math.round(bearing) % 360) + 360) % 360
    readonly property string cameraReadout: "CAM  " + ("00" + cameraBearing).slice(-3) + "°  /  "
                                             + "ZOOM " + (homeDistance / distance).toFixed(2) + "×"

    function resetCamera() {
        ++buildingCameraEditDepth
        try {
            target = homeTarget
            distance = Qt.binding(function() { return root.homeDistance })
            bearing = 0
            pitch = -58
        } finally {
            --buildingCameraEditDepth
        }
    }

    function rotateCamera(dx, dy) {
        ++buildingCameraEditDepth
        try {
            bearing -= dx * 0.25
            pitch = Math.max(-89, Math.min(-15, pitch - dy * 0.25))
        } finally {
            --buildingCameraEditDepth
        }
    }

    function zoomBy(notches) {
        if (!Number.isFinite(notches) || notches === 0)
            return
        const next = Math.max(25, Math.min(Math.max(14500, homeDistance * 1.35),
                                          distance * Math.pow(0.85, notches)))
        if (next !== distance) {
            ++buildingCameraEditDepth
            try {
                distance = next
            } finally {
                --buildingCameraEditDepth
            }
        }
    }

    View3D {
        id: viewport
        anchors.fill: parent
        renderMode: View3D.Offscreen
        readonly property real renderScale: root.replayRenderPercent / 100.0
        readonly property real scaledWidth: width * Screen.devicePixelRatio * renderScale
        readonly property real scaledHeight: height * Screen.devicePixelRatio * renderScale
        // Keep Qt's automatic sizing for the default and tiny viewports.
        // Scaling affects the backing texture, never the logical item or mouse area.
        readonly property bool useExplicitSize: renderScale < 1 && scaledWidth >= 128 && scaledHeight >= 128
        explicitTextureWidth: useExplicitSize ? Math.round(scaledWidth) : 0
        explicitTextureHeight: useExplicitSize ? Math.round(scaledHeight) : 0
        Node { objectName: "staticGeometryOwner" }
        Node { objectName: "vegetationGeometryOwner" }
        Node { objectName: "projectileGeometryOwner" }
        environment: SceneEnvironment {
            antialiasingMode: root.replayMsaaSamples === 0 ? SceneEnvironment.NoAA : SceneEnvironment.MSAA
            antialiasingQuality: root.replayMsaaSamples === 2 ? SceneEnvironment.Medium
                                 : root.replayMsaaSamples === 8 ? SceneEnvironment.VeryHigh : SceneEnvironment.High
            backgroundMode: SceneEnvironment.Color
            clearColor: root.sensorClearColor
        }
        camera: sensorCamera
        Node {
            position: root.target
            eulerRotation.y: root.bearing
            Node {
                eulerRotation.x: root.pitch
                PerspectiveCamera {
                    id: sensorCamera
                    z: root.distance
                    clipNear: root.nearSlabProven && projectileModels.count === 0 && shotPreviewModels.count === 0
                              && terminalTrailModels.count === 0
                              ? 8 : Math.max(0.2, root.distance / 5000)
                    clipFar: Math.max(40000, root.distance + 2 * root.groundHalfExtent.length())
                    fieldOfView: 51
                    fieldOfViewOrientation: PerspectiveCamera.Vertical
                }
            }
        }
        DirectionalLight {
            eulerRotation: Qt.vector3d(-53, -37, 0)
            brightness: 0.94
            ambientColor: "#696c80"
        }
        Texture {
            id: forestMaskTexture
            source: root.forestMaskSource
            generateMipmaps: true
            minFilter: Texture.Linear
            mipFilter: Texture.Linear
            magFilter: Texture.Nearest
            tilingModeHorizontal: Texture.ClampToEdge
            tilingModeVertical: Texture.ClampToEdge
        }
        component SensorFacetMaterial: CustomMaterial {
            property bool elevationTint: false
            property vector2d elevationRange: Qt.vector2d(0, 1)
            property color sensorColor
            property real sensorRoughness: 1.0
            property real sensorSpecular: 0.0
            property real terrainGridStrength: 0.0
            property bool useForestMask: false
            property vector2d forestFootprint: root.forestMaskFootprint
            property color forestColor: "#1e562c"
            property TextureInput forestCoverage: TextureInput {
                // Keep the sampler binding stable on toggle; the fragment
                // uniform alone controls whether it contributes to terrain.
                texture: forestMaskTexture
            }
            fragmentShader: "shaders/replay_facets.frag"
        }
        SensorFacetMaterial {
            id: terrainMaterial
            sensorColor: "#2b2c34"
        }
        SensorFacetMaterial {
            id: griddedTerrainMaterial
            elevationTint: root.tacticalHeight
            elevationRange: Qt.vector2d(root.homeTarget.y - root.groundHalfExtent.y,
                                        Math.max(1, 2 * root.groundHalfExtent.y))
            sensorColor: terrainMaterial.sensorColor
            terrainGridStrength: 0.21
            useForestMask: root.forestMaskEnabled
        }
        component UnitLowPolyMaterial: SensorFacetMaterial {
            property real lightBands: 1.0
            property real edgeStrength: 0.0
            property real faceContrast: 0.24
            fragmentShader: "shaders/replay_unit_low_poly.frag"
        }
        UnitLowPolyMaterial {
            id: blueUnitMaterial
            sensorColor: "#9deeff"
        }
        UnitLowPolyMaterial {
            id: redUnitMaterial
            sensorColor: "#ffaba3"
        }
        UnitLowPolyMaterial {
            id: selectedUnitMaterial
            sensorColor: "#ffd17a"
        }
        UnitLowPolyMaterial {
            id: modelMaterial
            sensorColor: "#e8eaf3"
            sensorRoughness: 0.88
            sensorSpecular: 0.1
        }
        PrincipledMaterial {
            id: foundationMaterial
            baseColor: "#363943"
            roughness: 1.0
            specularAmount: 0
        }
        PrincipledMaterial {
            id: markingsMaterial
            baseColor: "#777b88"
            roughness: 1.0
            specularAmount: 0
        }
        PrincipledMaterial {
            id: roadMaterial
            baseColor: "#626571"
            roughness: 1.0
            specularAmount: 0
        }
        PrincipledMaterial {
            id: bridgeMaterial
            baseColor: "#747885"
            roughness: 1.0
            specularAmount: 0
        }
        PrincipledMaterial {
            id: roadDecalMaterial
            baseColor: "#808492"
            roughness: 1.0
            specularAmount: 0
        }
        SensorFacetMaterial {
            id: buildingMaterial
            sensorColor: "#686a78"
        }
        CustomMaterial {
            id: translucentSceneryMaterial
            property color sensorColor: buildingMaterial.sensorColor
            property real sensorRoughness: 1.0
            property real sensorSpecular: 0.0
            depthDrawMode: Material.NeverDepthDraw
            fragmentShader: "shaders/replay_building.frag"
        }
        CustomMaterial {
            id: bakedBuildingMaterial
            property color sensorColor: translucentSceneryMaterial.sensorColor
            property real sensorRoughness: translucentSceneryMaterial.sensorRoughness
            property real sensorSpecular: translucentSceneryMaterial.sensorSpecular
            depthDrawMode: translucentSceneryMaterial.depthDrawMode
            fragmentShader: "shaders/replay_vegetation_baked.frag"
        }
        component GarrisonMaterial: CustomMaterial {
            required property color sideColor
            property color sensorColor: Qt.rgba(0.62 * buildingMaterial.sensorColor.r + 0.38 * sideColor.r,
                                                0.62 * buildingMaterial.sensorColor.g + 0.38 * sideColor.g,
                                                0.62 * buildingMaterial.sensorColor.b + 0.38 * sideColor.b, 1)
            property real sensorRoughness: translucentSceneryMaterial.sensorRoughness
            property real sensorSpecular: translucentSceneryMaterial.sensorSpecular
            depthDrawMode: Material.NeverDepthDraw
            fragmentShader: "shaders/replay_building.frag"
        }
        GarrisonMaterial { id: blueBuilding; sideColor: blueUnitMaterial.sensorColor }
        GarrisonMaterial { id: redBuilding; sideColor: redUnitMaterial.sensorColor }
        GarrisonMaterial {
            id: blueBakedBuilding
            sideColor: blueUnitMaterial.sensorColor
            fragmentShader: "shaders/replay_vegetation_baked.frag"
        }
        GarrisonMaterial {
            id: redBakedBuilding
            sideColor: redUnitMaterial.sensorColor
            fragmentShader: "shaders/replay_vegetation_baked.frag"
        }
        function buildingMaterialFor(mesh, side) {
            const baked = mesh && mesh.objectName === "bakedBuildingFaces"
            if (side === "blue")
                return baked ? blueBakedBuilding : blueBuilding
            if (side === "red")
                return baked ? redBakedBuilding : redBuilding
            return baked ? bakedBuildingMaterial : translucentSceneryMaterial
        }
        CustomMaterial {
            id: vegetationMaterial
            property color sensorColor: translucentSceneryMaterial.sensorColor
            property real sensorRoughness: translucentSceneryMaterial.sensorRoughness
            property real sensorSpecular: translucentSceneryMaterial.sensorSpecular
            depthDrawMode: translucentSceneryMaterial.depthDrawMode
            fragmentShader: "shaders/replay_vegetation.frag"
        }
        CustomMaterial {
            id: bakedVegetationMaterial
            property color sensorColor: vegetationMaterial.sensorColor
            property real sensorRoughness: vegetationMaterial.sensorRoughness
            property real sensorSpecular: vegetationMaterial.sensorSpecular
            depthDrawMode: vegetationMaterial.depthDrawMode
            fragmentShader: "shaders/replay_vegetation_baked.frag"
        }
        PrincipledMaterial {
            id: nominalWaterMaterial
            baseColor: "#3c6079"
            roughness: 1.0
            specularAmount: 0
            cullMode: Material.NoCulling
        }
        Node { id: mergedBuildingDrawOwner }
        Repeater3D {
            model: root.terrain
            delegate: Model {
                required property var modelData
                id: terrainHitModel
                objectName: modelData.objectName === "" ? "tacticalGround" : ""
                required property int index
                readonly property var garrisonDraws: root.mergedGarrisonDraws[index]
                readonly property var mergedDrawMesh: garrisonDraws ? garrisonDraws.base : root.mergedBuildingDraws[index]
                geometry: modelData
                visible: (modelData.objectName !== "nominalWater" || root.showNominalWater)
                         && (modelData.objectName !== "vegetationPreview" || root.showVegetationPreview)
                opacity: (garrisonDraws || mergedDrawMesh) ? 0.0 : (modelData.objectName === "buildingPreview" || modelData.objectName === "vegetationPreview" ? 0.55 : 1.0)
                Loader3D {
                    parent: mergedBuildingDrawOwner
                    active: terrainHitModel.visible && !!terrainHitModel.mergedDrawMesh
                    sourceComponent: Component {
                        Model {
                            geometry: terrainHitModel.mergedDrawMesh
                            opacity: 0.55
                            pickable: false
                            materials: [translucentSceneryMaterial]
                        }
                    }
                }
                Repeater3D {
                    parent: mergedBuildingDrawOwner
                    model: terrainHitModel.visible && terrainHitModel.garrisonDraws ? ["blue", "red"] : []
                    delegate: Model {
                        required property string modelData
                        geometry: terrainHitModel.garrisonDraws ? (terrainHitModel.garrisonDraws[modelData] || null) : null
                        visible: !!geometry
                        opacity: 0.55
                        pickable: false
                        materials: [viewport.buildingMaterialFor(geometry, modelData)]
                    }
                }
                pickable: visible && modelData.objectName !== "vegetationPreview"
                readonly property bool unitPickThrough: modelData.objectName === "buildingPreview"
                materials: [modelData.objectName === "nominalWater" ? nominalWaterMaterial
                            : modelData.objectName === "vegetationPreview" ? vegetationMaterial
                            : modelData.objectName === "airportMarkings" ? markingsMaterial
                           : modelData.objectName === "airportFoundation" ? foundationMaterial
                           : modelData.objectName === "roadDecals" ? roadDecalMaterial
                            : modelData.objectName === "bridge" ? bridgeMaterial
                             : modelData.objectName === "road" ? roadMaterial
                            : modelData.objectName === "buildingPreview" ? translucentSceneryMaterial
                             : modelData.objectName === "" ? griddedTerrainMaterial : terrainMaterial]
            }
        }
        Repeater3D {
            model: root.objectiveBorders
            delegate: Model {
                required property var modelData
                geometry: modelData.lineGeometry
                pickable: false
                materials: [objectiveBorderMaterial]
                PrincipledMaterial {
                    id: objectiveBorderMaterial
                    lighting: PrincipledMaterial.NoLighting
                    baseColor: modelData.color
                    depthDrawMode: Material.NeverDepthDraw
                }
            }
        }
        Node { id: buildingDrawOwner }
        Repeater3D {
            model: root.staticModels
            delegate: Model {
                id: buildingHitModel
                required property var unitMesh
                required property vector3d unitPosition
                required property quaternion unitRotation
                required property vector3d unitScale
                required property bool buildingVisible
                required property var buildingDrawMesh
                required property bool buildingInstanced
                required property string buildingTint
                readonly property bool drawIndividually: buildingVisible && !buildingInstanced
                // Keep original geometry and pose as the pick target even when
                // drawing a replacement or submitting the row via instancing.
                geometry: unitMesh
                position: unitPosition
                rotation: unitRotation
                scale: unitScale
                opacity: drawIndividually && !buildingDrawMesh ? 0.55 : 0.0
                readonly property bool unitPickThrough: true
                pickable: true
                materials: [viewport.buildingMaterialFor(null, buildingTint)]
                // An independent node avoids inheriting the zero opacity of the hit proxy.
                Loader3D {
                    parent: buildingDrawOwner
                    active: buildingHitModel.drawIndividually && !!buildingHitModel.buildingDrawMesh
                    sourceComponent: Component {
                        Model {
                            geometry: buildingHitModel.buildingDrawMesh
                            position: buildingHitModel.unitPosition
                            rotation: buildingHitModel.unitRotation
                            scale: buildingHitModel.unitScale
                            opacity: 0.55
                            pickable: false
                            materials: [viewport.buildingMaterialFor(geometry, buildingHitModel.buildingTint)]
                        }
                    }
                }
            }
        }
        Repeater3D {
            model: root.buildingBatches
            delegate: Model {
                required property var buildingBatchMesh
                required property var buildingBatchInstances
                geometry: buildingBatchMesh
                instancing: buildingBatchInstances
                opacity: 0.55
                pickable: false
                materials: [viewport.buildingMaterialFor(geometry, "")]
            }
        }
        Repeater3D {
            model: root.vegetationBatches
            delegate: Model {
                objectName: "roamingVegetationBatch"
                required property var vegetationMesh
                required property var vegetationInstances
                geometry: vegetationMesh
                instancing: vegetationInstances
                opacity: 0.55
                pickable: false
                materials: [vegetationMesh && vegetationMesh.objectName === "bakedVegetationFaces"
                            ? bakedVegetationMaterial : vegetationMaterial]
            }
        }
        PrincipledMaterial {
            id: projectileMaterial
            lighting: PrincipledMaterial.NoLighting
            baseColor: "#ffb76a"
        }
        PrincipledMaterial {
            id: projectileTrailMaterial
            lighting: PrincipledMaterial.NoLighting
            baseColor: "#ffac61"
        }
        component RecordedTrailSegment: Model {
            required property vector3d trailPosition
            required property quaternion trailRotation
            required property real trailLength
            required property real trailStrength
            source: "#Cylinder"
            position: trailPosition
            rotation: trailRotation
            readonly property real depth: trailPosition.minus(sensorCamera.scenePosition).dotProduct(sensorCamera.forward)
            readonly property real thickness: Math.max(0.15, 4 * Math.max(0, depth)
                                               * Math.tan(sensorCamera.fieldOfView * Math.PI / 360)
                                               / Math.max(1, viewport.height))
            // Qt's cylinder is 100 scene units across and 100 units tall.
            scale: Qt.vector3d(thickness / 100, trailLength / 100, thickness / 100)
            opacity: 0.82 * trailStrength
            materials: [projectileTrailMaterial]
            pickable: false
            castsShadows: false
            receivesShadows: false
        }
        Repeater3D {
            model: root.smokeClouds
            delegate: Model {
                required property vector3d smokePosition
                required property real smokeRadius
                required property real smokeStrength
                objectName: "replaySmokeCloud"
                source: "#Rectangle"
                position: smokePosition
                rotation: sensorCamera.sceneRotation
                scale: Qt.vector3d(smokeRadius / 50, smokeRadius / 50, 1)
                materials: [CustomMaterial {
                    property real replayStrength: smokeStrength
                    shadingMode: CustomMaterial.Unshaded
                    sourceBlend: CustomMaterial.SrcAlpha
                    destinationBlend: CustomMaterial.OneMinusSrcAlpha
                    depthDrawMode: Material.NeverDepthDraw
                    cullMode: Material.NoCulling
                    vertexShader: "shaders/replay_smoke.vert"
                    fragmentShader: "shaders/replay_smoke.frag"
                }]
                pickable: false
                castsShadows: false
                receivesShadows: false
            }
        }
        Repeater3D {
            model: root.projectileTrails
            delegate: RecordedTrailSegment { objectName: "recordedProjectileTrail" }
        }
        Repeater3D {
            id: terminalTrailModels
            model: root.projectileTerminalTrails
            delegate: RecordedTrailSegment { objectName: "terminalProjectileTrail" }
        }
        PrincipledMaterial {
            id: terminalHealthMaterial
            lighting: PrincipledMaterial.NoLighting
            cullMode: Material.NoCulling
            baseColor: "#ffc36b"
        }
        PrincipledMaterial {
            id: terminalStressMaterial
            lighting: PrincipledMaterial.NoLighting
            cullMode: Material.NoCulling
            baseColor: "#82d6f0"
        }
        Repeater3D {
            model: root.showTerminalAoE ? root.terminalAoERings : null
            delegate: Model {
                required property vector3d aoePosition
                required property real aoeRadius
                required property real aoeOpacity
                required property string aoeKind
                objectName: "recordedTerminalAoERing"
                geometry: root.terminalAoEGeometry
                position: aoePosition
                scale: Qt.vector3d(aoeRadius, 1, aoeRadius)
                opacity: aoeOpacity
                materials: [aoeKind === "health" ? terminalHealthMaterial : terminalStressMaterial]
                pickable: false
                castsShadows: false
                receivesShadows: false
            }
        }
        PrincipledMaterial {
            id: shotPreviewMaterial
            lighting: PrincipledMaterial.NoLighting
            baseColor: "#d6a0ff"
        }
        Repeater3D {
            id: shotPreviewModels
            model: root.shotPreviews
            delegate: Model {
                objectName: "estimatedShotPreview"
                required property vector3d trailPosition
                required property quaternion trailRotation
                required property real trailLength
                required property real trailStrength
                source: "#Cylinder"
                position: trailPosition
                rotation: trailRotation
                readonly property real depth: trailPosition.minus(sensorCamera.scenePosition).dotProduct(sensorCamera.forward)
                readonly property real thickness: Math.max(0.3, 6 * Math.max(0, depth)
                                                   * Math.tan(sensorCamera.fieldOfView * Math.PI / 360)
                                                   / Math.max(1, viewport.height))
                scale: Qt.vector3d(thickness / 100, trailLength / 100, thickness / 100)
                opacity: 0.9 * trailStrength
                materials: [shotPreviewMaterial]
                pickable: false
                castsShadows: false
                receivesShadows: false
            }
        }
        Repeater3D {
            id: projectileModels
            model: root.projectiles
            delegate: Model {
                objectName: "recordedProjectile"
                required property var projectileMesh
                required property vector3d projectilePosition
                required property quaternion projectileRotation
                required property vector3d projectileShape
                geometry: projectileMesh
                position: projectilePosition
                rotation: projectileRotation
                // Keep a small readable footprint through camera zoom using perspective depth.
                readonly property real depth: projectilePosition.minus(sensorCamera.scenePosition).dotProduct(sensorCamera.forward)
                readonly property real markerRadius: Math.max(0.35, 6 * Math.max(0, depth)
                                                     * Math.tan(sensorCamera.fieldOfView * Math.PI / 360)
                                                     / Math.max(1, viewport.height))
                scale: projectileShape.times(markerRadius)
                materials: [projectileMaterial]
                pickable: false
                castsShadows: false
                receivesShadows: false
            }
        }
        PrincipledMaterial {
            id: unitMovementTrailMaterial
            lighting: PrincipledMaterial.NoLighting
            baseColor: "#b5ffbf"
        }
        Repeater3D {
            model: root.selectedUnitTrail
            delegate: RecordedTrailSegment {
                objectName: "selectedUnitMovementTrail"
                materials: [unitMovementTrailMaterial]
            }
        }
        Repeater3D {
            id: unitModels
            model: root.units
            delegate: Model {
                required property string unitNetId
                required property string unitSide
                required property var unitMesh
                required property vector3d unitPosition
                required property quaternion unitRotation
                required property vector3d unitScale
                pickable: true
                geometry: unitMesh
                position: unitPosition
                rotation: unitRotation
                scale: unitScale
                materials: [unitNetId === root.selectedUnitNetId ? selectedUnitMaterial
                            : unitSide === "blue" ? blueUnitMaterial
                            : unitSide === "red" ? redUnitMaterial : modelMaterial]
            }
        }
    }
    // Screen annotations, deliberately not depth-tested scene objects.
    Item {
        id: thumbnailLayer
        anchors.fill: parent
        clip: true
        readonly property real zoomRatio: root.homeDistance / root.distance
        property int level: 0
        onZoomRatioChanged: {
            // Hysteresis across the two thresholds keeps camera jitter from flipping the layout.
            if (zoomRatio >= 5.0) level = 2
            else if (zoomRatio < 1.65) level = 0
            else if ((level === 2 && zoomRatio < 4.3) || (level === 0 && zoomRatio >= 2.0)) level = 1
        }
        readonly property int detail: root.detailOverride ? 2 : level
        readonly property int tileWidth: detail === 0 ? 48 : detail === 1 ? 118 : 156
        readonly property int tileHeight: detail === 0 ? 28 : detail === 1 ? 36 : 62
        onDetailChanged: schedulePacking()
        onTileWidthChanged: schedulePacking()
        onTileHeightChanged: schedulePacking()
        readonly property int tileGap: 3
        property var packed: []
        function schedulePacking() { Qt.callLater(pack) }
        onWidthChanged: schedulePacking()
        onHeightChanged: schedulePacking()
        function pack() {
            const rows = []
            if (width >= tileWidth && height >= tileHeight) {
                for (let i = 0; i < thumbnailItems.count; ++i) {
                    const item = thumbnailItems.itemAt(i)
                    if (item && item.eligible && item.garrisonSlot < 0 && !item.fixedWing)
                        rows.push(item)
                }
            }
            const byId = (a, b) => a.unitNetId < b.unitNetId ? -1 : a.unitNetId > b.unitNetId ? 1 : 0
            rows.sort((a, b) => b.priority - a.priority || a.point.y - b.point.y || a.point.x - b.point.x || byId(a, b))
            const stride = tileWidth + tileGap
            const pitch = tileHeight + tileGap
            const capacity = Math.floor((width + tileGap) / stride)
            const laneCount = Math.floor((height + tileGap) / pitch)
            const lanes = Array.from({length: laneCount}, () => [])
            const groups = Object.create(null)
            const counts = Object.create(null)
            for (const item of rows) {
                if (!detail && !item.priority && item.unitSide) {
                    const cell = item.unitSide + ":" + Math.floor(item.point.x / stride) + ":" + Math.floor(item.point.y / pitch)
                    if (groups[cell]) {
                        counts[groups[cell]]++
                        continue
                    }
                    groups[cell] = item.unitNetId
                    counts[item.unitNetId] = 1
                }
                const desiredY = item.point.y - tileHeight
                let lane = -1
                let nearest = Infinity
                for (let i = 0; i < laneCount; ++i) {
                    const distance = Math.abs(i * pitch - desiredY)
                    if (lanes[i].length < capacity && distance < nearest) {
                        lane = i
                        nearest = distance
                    }
                }
                if (lane >= 0)
                    lanes[lane].push(item)
            }
            const placed = []
            for (let lane = 0; lane < laneCount; ++lane) {
                const items = lanes[lane]
                if (!items.length)
                    continue
                items.sort((a, b) => a.point.x - b.point.x || byId(a, b))
                // Subtract each slot's spacing, then merge overlapping groups at
                // the mean desired offset. Clamp to the shared usable bounds.
                const blocks = []
                const maxOffset = width - tileWidth - (items.length - 1) * stride
                for (let i = 0; i < items.length; ++i) {
                    const block = {first: i, count: 1, total: items[i].point.x - tileWidth / 2 - i * stride}
                    while (blocks.length) {
                        const previous = blocks[blocks.length - 1]
                        if (previous.total / previous.count <= block.total / block.count)
                            break
                        blocks.pop()
                        block.first = previous.first
                        block.count += previous.count
                        block.total += previous.total
                    }
                    blocks.push(block)
                }
                for (const block of blocks) {
                    const offset = Math.max(0, Math.min(maxOffset, block.total / block.count))
                    for (let i = block.first; i < block.first + block.count; ++i) {
                        const item = items[i]
                        placed.push({netId: item.unitNetId, item: item, x: offset + i * stride, y: lane * pitch,
                                     count: counts[item.unitNetId] || 1})
                    }
                }
            }
            const positions = Object.create(null)
            for (const row of placed)
                positions[row.netId] = row
            packed = placed
            packedPositions = positions
        }
        property var packedPositions: ({})
        function thumbnailAt(x, y) {
            if (!root.showUnitThumbnails)
                return ""
            for (let i = thumbnailItems.count - 1; i >= 0; --i) {
                const item = thumbnailItems.itemAt(i)
                if (item && item.priority === 2 && item.visible && x >= item.x && x < item.x + item.width
                        && y >= item.y && y < item.y + item.height)
                    return item.unitNetId
            }
            for (let i = thumbnailItems.count - 1; i >= 0; --i) {
                const item = thumbnailItems.itemAt(i)
                if (item && item.garrisonSlot >= 0 && item.visible && x >= item.x && x < item.x + item.width
                        && y >= item.y && y < item.y + item.height)
                    return item.unitNetId
            }
            for (const row of packed) {
                if (row.item && row.item.visible && x >= row.x && x < row.x + tileWidth
                        && y >= row.y && y < row.y + tileHeight)
                    return row.netId
            }
            for (let i = thumbnailItems.count - 1; i >= 0; --i) {
                const item = thumbnailItems.itemAt(i)
                if (item && item.floatingAircraft && item.visible && x >= item.x && x < item.x + item.width
                        && y >= item.y && y < item.y + item.height)
                    return item.unitNetId
            }
            return ""
        }
        Repeater {
            id: thumbnailItems
            model: root.showUnitThumbnails ? root.unitThumbnails : null
            onItemAdded: thumbnailLayer.schedulePacking()
            onItemRemoved: thumbnailLayer.schedulePacking()
            delegate: Item {
                id: tile
                required property string unitNetId
                required property string unitSide
                required property vector3d unitPosition
                required property int garrisonSlot
                required property int garrisonCount
                required property bool fixedWing
                required property var unitCaption
                required property vector3d travelDirection
                readonly property int priority: unitNetId === root.priorityLabel ? 2 : unitNetId === root.followLabel ? 1 : 0
                onPriorityChanged: thumbnailLayer.schedulePacking()
                readonly property int countHere: placement && !inGarrison && !floatingAircraft ? placement.count : 1
                readonly property bool inGarrison: garrisonSlot >= 0
                readonly property bool floatingAircraft: fixedWing && !inGarrison
                readonly property vector3d anchorPoint: Qt.vector3d(unitPosition.x, unitPosition.y + (inGarrison ? 0 : 5), unitPosition.z)
                readonly property int columns: Math.max(1, Math.ceil(Math.sqrt(garrisonCount)))
                readonly property vector3d point: {
                    // mapFrom3DScene is a method, not a binding to camera/viewport state.
                    const projection = [viewport.width, viewport.height, sensorCamera.sceneTransform,
                                        sensorCamera.fieldOfView, sensorCamera.clipNear, sensorCamera.clipFar]
                    if (projection[0] <= 0 || projection[1] <= 0)
                        return Qt.vector3d(-1, -1, -1)
                    return viewport.mapFrom3DScene(anchorPoint)
                }
                readonly property real cameraDepth: sensorCamera.forward.dotProduct(anchorPoint.minus(sensorCamera.scenePosition))
                readonly property bool eligible: cameraDepth > sensorCamera.clipNear && cameraDepth < sensorCamera.clipFar
                    && point.x >= 0 && point.x < viewport.width && point.y >= 0 && point.y < viewport.height
                readonly property var placement: thumbnailLayer.packedPositions[unitNetId]
                onPointChanged: { if (!floatingAircraft) thumbnailLayer.schedulePacking() }
                onEligibleChanged: { if (!floatingAircraft) thumbnailLayer.schedulePacking() }
                onGarrisonSlotChanged: thumbnailLayer.schedulePacking()
                onFixedWingChanged: thumbnailLayer.schedulePacking()
                width: inGarrison ? 32 : thumbnailLayer.tileWidth
                height: inGarrison ? 20 : thumbnailLayer.tileHeight
                x: inGarrison ? point.x - width / 2 + (garrisonSlot % columns - (columns - 1) / 2) * (width + 2)
                   : floatingAircraft ? Math.max(0, Math.min(thumbnailLayer.width - width, point.x - width / 2))
                   : placement ? placement.x : 0
                y: inGarrison ? point.y + 4 + Math.floor(garrisonSlot / columns) * (height + 2)
                   : floatingAircraft ? Math.max(0, Math.min(thumbnailLayer.height - height, point.y - height))
                   : placement ? placement.y : 0
                z: priority ? priority + 1 : inGarrison ? 1 : floatingAircraft ? -1 : 0
                visible: eligible && (inGarrison || (floatingAircraft
                         ? thumbnailLayer.width >= width && thumbnailLayer.height >= height : !!placement))
                Rectangle {
                    anchors.fill: parent
                    visible: tile.inGarrison || thumbnailLayer.detail > 0 || artwork.status !== Image.Ready
                    color: artwork.status === Image.Ready || thumbnailLayer.detail > 0 ? "#ed152028"
                           : tile.unitSide === "blue" ? blueUnitMaterial.sensorColor
                           : tile.unitSide === "red" ? redUnitMaterial.sensorColor : "#9ca4ae"
                }
                Image {
                    id: artwork
                    x: 1
                    anchors.verticalCenter: parent.verticalCenter
                    width: Math.min(parent.width - 2, 46)
                    height: Math.min(parent.height - 2, 30)
                    source: root.unitThumbnailSources[tile.unitNetId] || ""
                    fillMode: Image.PreserveAspectFit
                }
                Text {
                    anchors.centerIn: parent
                    visible: (tile.inGarrison || thumbnailLayer.detail === 0) && artwork.status !== Image.Ready
                    text: tile.unitNetId
                    color: "#101419"
                    font.pixelSize: 10
                    width: parent.width - 2
                    horizontalAlignment: Text.AlignHCenter
                    fontSizeMode: Text.HorizontalFit
                }
                Column {
                    visible: !tile.inGarrison && thumbnailLayer.detail > 0
                    x: artwork.status === Image.Ready ? 49 : 5
                    width: Math.max(0, parent.width - x - (tile.travelDirection.length() > 0 ? 15 : 3))
                    anchors.verticalCenter: parent.verticalCenter
                    Text {
                        width: parent.width
                        color: "#f4f7fb"
                        textFormat: Text.PlainText
                        text: tile.unitCaption[0]
                        font.pixelSize: 11
                        elide: Text.ElideRight
                    }
                    Text {
                        width: parent.width
                        color: "#c3dbe6"
                        textFormat: Text.PlainText
                        text: tile.unitCaption[1]
                        font.pixelSize: 10
                        elide: Text.ElideRight
                    }
                    Text {
                        visible: thumbnailLayer.detail === 2
                        width: parent.width
                        color: "#c3dbe6"
                        textFormat: Text.PlainText
                        text: tile.unitCaption[2]
                        font.pixelSize: 10
                        elide: Text.ElideRight
                    }
                    Text {
                        visible: thumbnailLayer.detail === 2
                        width: parent.width
                        color: "#e2c48e"
                        textFormat: Text.PlainText
                        text: tile.unitCaption[3]
                        font.pixelSize: 10
                        elide: Text.ElideRight
                    }
                }
                Rectangle {
                    visible: tile.countHere > 1
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    height: 15
                    width: countText.implicitWidth + 6
                    color: "#111921"
                    Text {
                        id: countText
                        anchors.centerIn: parent
                        text: "×" + tile.countHere
                        color: "#ffffff"
                        font.pixelSize: 11
                    }
                }
                Text {
                    visible: thumbnailLayer.detail > 0 && !tile.inGarrison && tile.travelDirection.length() > 0
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 2
                    text: "↑"
                    color: "#ffd57a"
                    font.pixelSize: 13
                    rotation: {
                        if (!visible) return 0
                        const delta = viewport.mapFrom3DScene(tile.anchorPoint.plus(tile.travelDirection.times(10))).minus(tile.point)
                        return Math.atan2(delta.x, -delta.y) * 180 / Math.PI
                    }
                }
                Rectangle {
                    anchors.fill: parent
                    color: "transparent"
                    border.color: tile.priority ? "#ffc45d" : tile.unitSide === "blue" ? blueUnitMaterial.sensorColor
                                : tile.unitSide === "red" ? redUnitMaterial.sensorColor : "#9ca4ae"
                    border.width: tile.priority ? 2 : 1
                }
            }
        }
    }
    Item {
        anchors.fill: viewport
        clip: true
        Repeater {
            model: root.destructionMarkers
            delegate: Rectangle {
                required property var modelData
                readonly property vector3d point: {
                    const projection = [viewport.width, viewport.height, sensorCamera.sceneTransform,
                                        sensorCamera.fieldOfView, sensorCamera.clipNear, sensorCamera.clipFar]
                    if (projection[0] <= 0 || projection[1] <= 0)
                        return Qt.vector3d(-1, -1, -1)
                    return viewport.mapFrom3DScene(modelData.position)
                }
                readonly property real cameraDepth: sensorCamera.forward.dotProduct(
                    modelData.position.minus(sensorCamera.scenePosition))
                visible: cameraDepth > sensorCamera.clipNear && cameraDepth < sensorCamera.clipFar
                         && point.x >= 0 && point.x < viewport.width && point.y >= 0 && point.y < viewport.height
                x: point.x - width / 2
                y: point.y + 3
                width: destructionText.implicitWidth + 10
                height: destructionText.implicitHeight + 4
                color: "#db222832"
                border.color: modelData.state === "pending" ? "#e8cf80" : "#a4adba"
                radius: 3
                Text {
                    id: destructionText
                    anchors.centerIn: parent
                    color: "#f1f4f8"
                    textFormat: Text.PlainText
                    text: modelData.state === "pending" ? root.viewportLabels.destructionPending : root.viewportLabels.wreckUnknown
                }
            }
        }
        Repeater {
            model: root.objectiveMarkers
            delegate: Rectangle {
                required property var modelData
                readonly property vector3d point: {
                    const projection = [viewport.width, viewport.height, sensorCamera.sceneTransform,
                                        sensorCamera.fieldOfView, sensorCamera.clipNear, sensorCamera.clipFar]
                    if (projection[0] <= 0 || projection[1] <= 0)
                        return Qt.vector3d(-1, -1, -1)
                    return viewport.mapFrom3DScene(modelData.position)
                }
                readonly property real cameraDepth: sensorCamera.forward.dotProduct(
                    modelData.position.minus(sensorCamera.scenePosition))
                visible: cameraDepth > sensorCamera.clipNear && cameraDepth < sensorCamera.clipFar
                         && point.x >= 0 && point.x < viewport.width && point.y >= 0 && point.y < viewport.height
                x: point.x - width / 2
                y: point.y - height - 5
                width: markerText.implicitWidth + 12
                height: markerText.implicitHeight + 6
                color: "#db25221d"
                border.color: "#e8cf80"
                radius: 3
                Rectangle {
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: parent.height + 2
                    width: 5
                    height: 5
                    radius: 2.5
                    color: "#e8cf80"
                }
                Text {
                    id: markerText
                    anchors.centerIn: parent
                    color: "#fff1cd"
                    textFormat: Text.PlainText
                    text: modelData.estimate ? modelData.label + "  |  " + modelData.estimate : modelData.label
                }
            }
        }
    }
    Canvas {
        id: tactics
        anchors.fill: parent
        visible: root.tacticalLines.length > 0
        property var layers: root.tacticalLines
        property matrix4x4 cameraTransform: sensorCamera.sceneTransform
        onCameraTransformChanged: if (visible) requestPaint()
        onLayersChanged: requestPaint()
        onVisibleChanged: if (visible) requestPaint()
        onWidthChanged: if (visible) requestPaint()
        onHeightChanged: if (visible) requestPaint()
        onPaint: {
            const c = getContext("2d")
            c.clearRect(0, 0, width, height)
            c.font = "bold 13px sans-serif"
            const labelBoxes = []
            for (const line of layers) {
                const points = []
                let gap = false
                for (const v of line.points) {
                    const world = Qt.vector3d(v[0] - 4500, v[1], 4500 - v[2])
                    const depth = sensorCamera.forward.dotProduct(world.minus(sensorCamera.scenePosition))
                    const shown = depth > sensorCamera.clipNear && depth < sensorCamera.clipFar
                    if (!shown) gap = true
                    points.push(shown ? viewport.mapFrom3DScene(world) : null)
                }
                c.beginPath()
                c.strokeStyle = line.color
                c.fillStyle = line.color
                c.lineWidth = line.grid ? 1 : 2
                c.globalAlpha = line.grid ? .47 : 1
                let previous = null
                for (const p of points) {
                    if (p && previous) c.lineTo(p.x, p.y)
                    else if (p) c.moveTo(p.x, p.y)
                    previous = p
                }
                if (line.fill && !gap) {
                    c.closePath()
                    c.globalAlpha = .18
                    c.fill()
                    c.globalAlpha = 1
                }
                c.stroke()
                c.globalAlpha = 1
                const tip = points[points.length - 1]
                const tail = points[points.length - 2]
                if (!tip) continue
                if (line.arrow && tail) {
                    const angle = Math.atan2(tip.y - tail.y, tip.x - tail.x)
                    c.beginPath()
                    c.moveTo(tip.x, tip.y)
                    for (const delta of [-.44, .44])
                        c.lineTo(tip.x - 13*Math.cos(angle + delta), tip.y - 13*Math.sin(angle + delta))
                    c.closePath()
                    c.fill()
                }
                if (line.label) {
                    const w = c.measureText(line.label).width + 10
                    let x = tip.x + 4, y = tip.y - 19
                    if (line.spawn) {
                        c.beginPath()
                        c.moveTo(tip.x, tip.y - 7)
                        c.lineTo(tip.x + 7, tip.y)
                        c.lineTo(tip.x, tip.y + 7)
                        c.lineTo(tip.x - 7, tip.y)
                        c.closePath()
                        c.fill()
                        c.strokeStyle = "#101a26"
                        c.stroke()
                        let placed = false
                        for (const offset of [[8,-21], [-w-8,-21], [8,0], [-w-8,0], [-w/2,-29], [-w/2,8]]) {
                            x = tip.x + offset[0]
                            y = tip.y + offset[1]
                            if (x < 0 || y < 0 || x+w > width || y+21 > height) continue
                            if (labelBoxes.some(b => x < b.right && x+w > b.x && y < b.bottom && y+21 > b.y)) continue
                            placed = true
                            break
                        }
                        if (!placed) continue
                    } else {
                        c.fillRect(tip.x - 2, tip.y - 2, 4, 4)
                    }
                    labelBoxes.push({x: x, y: y, right: x+w, bottom: y+21})
                    c.fillStyle = "#101a26"
                    c.fillRect(x, y, w, 21)
                    c.fillStyle = line.color
                    c.fillText(line.label, x + 5, y + 15)
                }
            }
        }
    }
    MouseArea {
        id: mouseSurface
        anchors.fill: parent
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        cursorShape: root.tacticalPick ? Qt.CrossCursor : Qt.ArrowCursor
        property real lastX
        property real lastY
        property int dragButton
        property bool movedSincePress: false
        property string pressedThumbnail: ""
        property string lastClickedThumbnail: ""
        onPressed: mouse => {
            pressedThumbnail = mouse.button === Qt.LeftButton ? thumbnailLayer.thumbnailAt(mouse.x, mouse.y) : ""
            lastX = mouse.x
            lastY = mouse.y
            dragButton = mouse.button
            movedSincePress = false
        }
        function unitAt(x, y) {
            // No unit delegate can yield a unit ID when the model is empty.
            if (unitModels.count === 0)
                return ""
            // Ignore only explicitly translucent blockers; opaque terrain
            // still occludes units, and building hits remain available to other callers.
            for (const result of viewport.pickAll(x, y)) {
                const hit = result.objectHit
                if (!hit || hit.unitPickThrough === true)
                    continue
                return typeof hit.unitNetId === "string" ? hit.unitNetId : ""
            }
            return ""
        }
        onClicked: mouse => {
            lastClickedThumbnail = ""
            if (mouse.button !== Qt.LeftButton || movedSincePress || mouse.x !== lastX || mouse.y !== lastY)
                return
            if (root.tacticalPick) {
                for (const result of viewport.pickAll(mouse.x, mouse.y)) {
                    if (result.objectHit && result.objectHit.objectName === "tacticalGround") {
                        root.groundPicked(result.scenePosition.x + 4500, 4500 - result.scenePosition.z)
                        return
                    }
                }
                root.groundMissed()
                return
            }
            const thumbnail = thumbnailLayer.thumbnailAt(mouse.x, mouse.y)
            if (pressedThumbnail !== thumbnail)
                return
            lastClickedThumbnail = thumbnail
            const netId = thumbnail || unitAt(mouse.x, mouse.y)
            if (netId.length)
                root.unitPicked(netId)
        }
        onPositionChanged: mouse => {
            if (!pressed || (mouse.x === lastX && mouse.y === lastY)) return
            if (!movedSincePress)
                root.cameraReleased()
            movedSincePress = true
            if (dragButton === Qt.RightButton) {
                const angle = root.bearing * Math.PI / 180
                const scale = root.distance / Math.max(1, height)
                const dx = -(mouse.x - lastX) * scale
                const dz = -(mouse.y - lastY) * scale
                ++root.buildingCameraEditDepth
                try {
                    root.target = Qt.vector3d(root.target.x + dx * Math.cos(angle) + dz * Math.sin(angle),
                                              root.target.y,
                                              root.target.z - dx * Math.sin(angle) + dz * Math.cos(angle))
                } finally {
                    --root.buildingCameraEditDepth
                }
            } else {
                root.rotateCamera(mouse.x - lastX, mouse.y - lastY)
            }
            lastX = mouse.x
            lastY = mouse.y
        }
        onDoubleClicked: mouse => {
            if (root.tacticalPick && mouse.button === Qt.LeftButton) return
            if (mouse.button === Qt.RightButton) {
                root.cameraReleased()
                root.resetCamera()
            } else if (mouse.button === Qt.LeftButton && mouse.modifiers === Qt.NoModifier) {
                const thumbnail = thumbnailLayer.thumbnailAt(mouse.x, mouse.y)
                if (thumbnail !== lastClickedThumbnail)
                    return  // Repacking between clicks must not follow a different unit.
                const netId = thumbnail || unitAt(mouse.x, mouse.y)
                if (netId.length)
                    root.unitFollowRequested(netId)
            }
        }
        onWheel: wheel => {
            if (wheel.angleDelta.y !== 0)
                root.zoomBy(wheel.angleDelta.y / 120)
            wheel.accepted = true
        }
    }
    Row {
        visible: root.showCameraOverlay
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: 14
        spacing: 12
        Repeater {
            model: [
                {label: "● " + root.viewportLabels.blue, color: blueUnitMaterial.sensorColor},
                {label: "■ " + root.viewportLabels.red, color: redUnitMaterial.sensorColor},
                {label: root.viewportLabels.unknown, color: modelMaterial.sensorColor},
                {label: "▰ " + root.viewportLabels.selected, color: selectedUnitMaterial.sensorColor},
                {label: "▼ " + root.viewportLabels.following, color: modelMaterial.sensorColor}
            ]
            delegate: Text {
                required property var modelData
                text: modelData.label
                color: modelData.color
                style: Text.Outline
                styleColor: "#080911"
                font.pixelSize: 12
            }
        }
    }
    Text {
        visible: root.showCameraOverlay
        anchors.top: parent.top
        anchors.right: parent.right
        anchors.margins: 14
        text: root.cameraReadout
        color: "#b7bec9"
        style: Text.Outline
        styleColor: "#080911"
        font.family: "monospace"
        font.pixelSize: 12
    }
    Rectangle {
        visible: root.showCameraOverlay
        anchors.centerIn: parent
        width: 24; height: 1
        color: "#a5b4aa"
        opacity: 0.35
    }
    Rectangle {
        visible: root.showCameraOverlay
        anchors.centerIn: parent
        width: 1; height: 24
        color: "#a5b4aa"
        opacity: 0.35
    }
}
