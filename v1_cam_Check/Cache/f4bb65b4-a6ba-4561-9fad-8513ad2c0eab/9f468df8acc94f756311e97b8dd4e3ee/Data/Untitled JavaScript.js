//@input Asset.InternetModule internetModule
const cameraModule = require("LensStudio:CameraModule");

// REPLACE THIS with your computer's local Wi-Fi IP address
const WEBSOCKET_URL = "ws://192.168.X.X:8765"; 

// 1. Configure the Camera Request (Fixed uppercase CameraModule)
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
        // Encode the texture to a base64 JPEG (0.5 is the quality ratio)
        Base64.encodeJpeg(cameraTexture, 0.5, function(base64String) {
            ws.send(base64String);
        });
    }
});