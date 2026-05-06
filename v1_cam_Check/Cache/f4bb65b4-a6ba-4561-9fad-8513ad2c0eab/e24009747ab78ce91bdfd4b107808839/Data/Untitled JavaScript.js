//@input Asset.InternetModule internetModule
const cameraModule = require("LensStudio:CameraModule");

// REPLACE THIS with your computer's local Wi-Fi IP address

const WEBSOCKET_URL = "ws://10.106.80.10:8765";

try {
    // 1. Configure the Camera Request
    let cameraRequest = CameraModule.createCameraRequest();
    cameraRequest.cameraId = CameraModule.CameraId.Default_Color;
    cameraRequest.imageSmallerDimension = 512; 

    let cameraTexture = cameraModule.requestCamera(cameraRequest);

    // 2. Connect the WebSocket using Lens Studio's InternetModule
    let ws = script.internetModule.createWebSocket(WEBSOCKET_URL);

    ws.onopen = function() {
        print("Successfully connected to Python WebSocket Server!");
    };

    ws.onerror = function(error) {
        print("WebSocket Error. Check your IP, port, and network connection.");
    };

    // 3. Intercept every new frame, compress it, and send it
    cameraTexture.control.onNewFrame.add(() => {
        // 1 corresponds to the WebSocket OPEN state
        if (ws.readyState === 1) {
            Base64.encodeJpeg(cameraTexture, 0.5, function(base64String) {
                ws.send(base64String);
            });
        }
    });

} catch (error) {
    // This catches the error in the desktop simulator so it doesn't break your project
    print("Notice: Raw camera feed is not supported in the desktop simulator. Please 'Push to Device' to run this code on your Spectacles.");
}