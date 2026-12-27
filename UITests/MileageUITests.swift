import XCTest

final class MileageUITests: XCTestCase {
    private let app = XCUIApplication()
    private let key = UUID().uuidString

    override func setUpWithError() throws {
        continueAfterFailure = false
        XCUIDevice.shared.orientation = .portrait
    }

    private func launch(_ scenario: String = "empty", large: Bool = false) {
        app.launchEnvironment = ["MILEAGE_TEST_ID": key, "MILEAGE_SCENARIO": scenario]
        app.launchArguments = ["-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        if large { app.launchArguments += ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"] }
        app.launch()
        XCTAssertTrue(app.tabBars.buttons["Trips"].waitForExistence(timeout: 10))
    }

    private func tap(_ element: XCUIElement, file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertTrue(element.waitForExistence(timeout: 5), file: file, line: line)
        for _ in 0..<4 where !element.isHittable { app.swipeUp() }
        XCTAssertTrue(element.isHittable, file: file, line: line)
        element.tap()
    }

    private func waitEnabled(_ element: XCUIElement) {
        let ready = expectation(for: NSPredicate(format: "exists == true AND enabled == true"), evaluatedWith: element)
        wait(for: [ready], timeout: 8)
    }

    func testFirstLaunchEmptyRestoreGateAndDisclosure() {
        launch()
        XCTAssertTrue(app.staticTexts["No trips yet"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Add trip"].isEnabled)
        tap(app.tabBars.buttons["Data"])
        waitEnabled(app.buttons["Restore JSON backup"])
        let warning = app.staticTexts.containing(NSPredicate(format: "label CONTAINS 'Plaintext exports'")).firstMatch
        XCTAssertTrue(warning.exists)
        XCTAssertTrue(warning.label.contains("GPS endpoints"))
    }

    func testAddVehicleManualEditAndConfirmedDeletion() throws {
        launch()
        tap(app.tabBars.buttons["Vehicles"])
        let name = app.textFields["Vehicle name"]
        tap(name)
        name.typeText("Synthetic")
        tap(app.buttons["Add"])
        XCTAssertTrue(app.staticTexts["Synthetic"].waitForExistence(timeout: 5))
        tap(app.tabBars.buttons["Trips"])
        tap(app.buttons["Add trip"])
        let miles = app.textFields["miles"]
        tap(miles)
        miles.typeText("12")
        tap(app.buttons["Save"])
        let trip = app.buttons["savedTrip"].firstMatch
        tap(trip)
        XCTAssertTrue(app.navigationBars["Edit Trip"].waitForExistence(timeout: 5))
        tap(miles)
        let previous = try XCTUnwrap(miles.value as? String)
        XCTAssertEqual(Double(previous), 12)
        miles.coordinate(withNormalizedOffset: CGVector(dx: 0.9, dy: 0.5)).tap()
        miles.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: previous.count))
        miles.typeText("123")
        XCTAssertEqual(miles.value as? String, "123")
        tap(app.buttons["Save"])
        let updated = expectation(for: NSPredicate(format: "exists == true AND label CONTAINS '123.00'"),
                                  evaluatedWith: trip)
        wait(for: [updated], timeout: 8)
        trip.swipeLeft()
        tap(app.buttons["Delete"])
        tap(app.buttons["Cancel"])
        XCTAssertTrue(trip.exists)
        trip.swipeLeft()
        tap(app.buttons["Delete"])
        tap(app.buttons["Delete trips"])
        XCTAssertTrue(app.staticTexts["No trips yet"].waitForExistence(timeout: 5))
        tap(app.tabBars.buttons["Data"])
        XCTAssertFalse(app.buttons["Restore JSON backup"].isEnabled)
    }

    func testManualVehicleAndCategorySurviveRelaunch() {
        launch("choices")
        tap(app.buttons["Add trip"])
        tap(app.buttons["tripVehicle"])
        tap(app.buttons["Second"])
        tap(app.buttons["tripCategory"])
        tap(app.buttons["Charity"])
        let miles = app.textFields["miles"]
        tap(miles)
        miles.typeText("7")
        tap(app.buttons["Save"])
        let trip = app.buttons["savedTrip"].firstMatch
        XCTAssertTrue(trip.waitForExistence(timeout: 5))
        app.terminate()
        launch("choices")
        XCTAssertTrue(trip.waitForExistence(timeout: 5))
        XCTAssertTrue(trip.label.contains("Second"))
        XCTAssertTrue(trip.label.contains("Charity"))
        XCTAssertTrue(trip.label.contains("7.00"))
    }

    func testSingleFixWarnsBeforeAndAfterStopping() {
        launch("stationary")
        tap(app.buttons["Start GPS"])
        waitEnabled(app.buttons["Stop & save"])
        let warning = app.staticTexts["noMovement"]
        XCTAssertTrue(warning.waitForExistence(timeout: 5))
        XCTAssertTrue(warning.label.contains("zero miles"))
        tap(app.buttons["Stop GPS"])
        XCTAssertTrue(app.buttons["Discard unfinished trip"].waitForExistence(timeout: 5))
        XCTAssertTrue(warning.exists)
        XCTAssertFalse(app.buttons["savedTrip"].firstMatch.exists)
    }

    func testManualValidationAndWriteFailurePreserveEditor() {
        launch("full")
        tap(app.buttons["Add trip"])
        tap(app.buttons["Save"])
        tap(app.alerts.buttons["OK"])
        let miles = app.textFields["miles"]
        tap(miles)
        miles.typeText("5")
        tap(app.buttons["Save"])
        XCTAssertTrue(app.alerts.staticTexts.containing(NSPredicate(format: "label CONTAINS 'not saved'")).firstMatch
            .waitForExistence(timeout: 5))
        tap(app.alerts.buttons["OK"])
        XCTAssertEqual(miles.value as? String, "5")
    }

    func testCorruptArchiveReadOnlyAcrossTabs() {
        launch("corrupt")
        tap(app.alerts.buttons["OK"])
        XCTAssertFalse(app.buttons["Add trip"].isEnabled)
        tap(app.tabBars.buttons["Data"])
        for name in ["Restore JSON backup", "Export CSV", "Export full JSON backup"] {
            XCTAssertTrue(app.buttons[name].exists)
            XCTAssertFalse(app.buttons[name].isEnabled)
        }
    }

    func testDeniedDoesNotCreateRecording() {
        launch("denied")
        tap(app.buttons["Start GPS"])
        XCTAssertTrue(app.staticTexts.containing(NSPredicate(format: "label CONTAINS 'disabled'")).firstMatch
            .waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Stop GPS"].exists)
    }

    func testNoFixStopPreserveAndConfirmDiscard() {
        launch("noFix")
        tap(app.buttons["Start GPS"])
        XCTAssertTrue(app.buttons["Stop & save"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Stop & save"].isEnabled)
        tap(app.buttons["Stop GPS"])
        tap(app.buttons["Discard unfinished trip"])
        tap(app.buttons["Cancel"])
        tap(app.buttons["Discard unfinished trip"])
        tap(app.buttons["Discard"])
        waitEnabled(app.buttons["Start GPS"])
    }

    func testTerminationLeavesStoppedDraftAndRecoverableDistance() {
        launch("record")
        tap(app.buttons["Start GPS"])
        waitEnabled(app.buttons["Stop & save"])
        app.terminate()
        launch("record")
        XCTAssertFalse(app.buttons["Stop GPS"].exists)
        tap(app.buttons["Save partial trip"])
        XCTAssertTrue(app.buttons["savedTrip"].firstMatch.waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["savedTrip"].firstMatch.label.contains("0.04"))
        tap(app.buttons["savedTrip"].firstMatch)
        XCTAssertTrue(app.navigationBars["Edit Trip"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.textFields["miles"].exists)
        XCTAssertTrue(app.staticTexts["Recorded distance"].exists)
    }

    func testSyntheticStopSaveAndBackgroundRoundTrip() {
        launch("record")
        tap(app.buttons["Start GPS"])
        waitEnabled(app.buttons["Stop & save"])
        XCUIDevice.shared.press(.home)
        app.activate()
        tap(app.buttons["Stop & save"])
        waitEnabled(app.buttons["Start GPS"])
        XCTAssertTrue(app.buttons["savedTrip"].firstMatch.label.contains("0.04"))
    }

    func testCompactPortraitLargeTextAndSafeArea() {
        launch("vehicle", large: true)
        let screen = app.windows.firstMatch.frame
        XCTAssertEqual(screen.width, 375, accuracy: 1)
        XCTAssertEqual(screen.height, 667, accuracy: 1)
        let start = app.buttons["Start GPS"]
        for _ in 0..<4 where !start.isHittable { app.swipeUp() }
        XCTAssertTrue(start.isHittable)
        XCTAssertTrue(screen.contains(start.frame))
        XCTAssertLessThanOrEqual(start.frame.maxY, app.tabBars.firstMatch.frame.minY + 1)
        XCTAssertGreaterThanOrEqual(start.frame.minY, app.navigationBars.firstMatch.frame.maxY - 1)
        tap(app.tabBars.buttons["Vehicles"])
        tap(app.tabBars.buttons["Data"])
        tap(app.tabBars.buttons["Trips"])
    }

    @available(iOS 17.0, *)
    func testAccessibilityLabelsDynamicTypeContrastAndHitRegions() throws {
        launch("vehicle")
        for tab in ["Trips", "Vehicles", "Data"] {
            tap(app.tabBars.buttons[tab])
            try app.performAccessibilityAudit()
        }
    }
}
