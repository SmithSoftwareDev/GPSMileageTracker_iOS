// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "GPSMileageTracker",
    platforms: [.iOS(.v16)],
    products: [.library(name: "MilesCore", targets: ["MilesCore"])],
    targets: [
        .target(name: "MilesCore"),
        .testTarget(name: "MilesCoreTests", dependencies: ["MilesCore"], resources: [.copy("Fixtures")])
    ]
)
