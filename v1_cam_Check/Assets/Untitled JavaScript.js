//@input Asset.InternetModule internetModule
//@input Asset.Texture cameraTexture

const WEBSOCKET_URL = "ws://10.106.80.142:8765";

let ws = null;
let isWsOpen = false;
let frameCount = 0;
let isEncoding = false; // Lock to prevent memory overflow

try {
    ws = script.internetModule.createWebSocket(WEBSOCKET_URL);
    ws.onopen  = function()  { 
        print("WebSocket connected! Ready to send data."); 
        isWsOpen = true; 
    };
    ws.onerror = function(e) { print("WebSocket error: " + e); };
    ws.onclose = function()  { 
        print("WebSocket closed."); 
        isWsOpen = false; 
    };
} catch (error) {
    print("Initial setup error: " + error);
}

if (script.cameraTexture) {
    print("Texture linked. Starting Update loop...");
    
    script.createEvent("UpdateEvent").bind(function () {
        // Only run if socket is open and we aren't currently busy encoding
        if (!isWsOpen || isEncoding) return; 

        frameCount++;
        
        if (frameCount % 30 === 0) {
            print("Grabbing frame " + frameCount + " for encoding...");
        }

        isEncoding = true; 
        
        try {
            // Using the native Lens Studio Base64 API
            // Arguments: texture, onSuccessCallback, onFailureCallback, compressionQuality (1=Low), encodingType (1=JPG)
            Base64.encodeTextureAsync(
                script.cameraTexture,
                function (b64) {
                    if (frameCount % 30 === 0) {
                        print("Encoding successful! Sending frame...");
                    }
                    if (ws && isWsOpen) {
                        ws.send(b64);
                    }
                    isEncoding = false; // Unlock for next frame
                },
                function (errorMsg) {
                    print("Error encoding frame: " + errorMsg);
                    isEncoding = false; // Unlock on error
                },
                1, // CompressionQuality.LowQuality
                1  // EncodingType.Jpg
            );
        } catch (e) {
            print("Catch block error: " + e);
            isEncoding = false;
        }
    });
} else {
    print("ERROR: Please assign the Device Camera Texture in the Inspector.");
}