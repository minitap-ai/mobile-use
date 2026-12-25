from minitap.mobile_use.context import DevicePlatform, MobileUseContext
from minitap.mobile_use.controllers.android_controller import AndroidDeviceController
from minitap.mobile_use.controllers.device_controller import MobileDeviceController
from minitap.mobile_use.controllers.ios_controller import iOSDeviceController
from minitap.mobile_use.utils.logger import get_logger

logger = get_logger(__name__)


def create_device_controller(ctx: MobileUseContext) -> MobileDeviceController:
    platform = ctx.device.mobile_platform
    if ctx.poco_client is not None and (
        platform != DevicePlatform.ANDROID or ctx.cloud_android_controller is not None
    ):
        raise ValueError("Poco hierarchy requires a local Android device")

    if platform == DevicePlatform.ANDROID:
        if ctx.cloud_android_controller is not None:
            logger.info(f"Using cloud Android controller for device {ctx.device.device_id}")
            return ctx.cloud_android_controller

        if ctx.adb_client is None:
            raise ValueError("ADB client not initialized for Android device")

        if ctx.ui_adb_client is None:
            raise ValueError("UIAutomator client not initialized for Android device")

        logger.info(f"Creating Android controller for device {ctx.device.device_id}")
        controller = AndroidDeviceController(
            device_id=ctx.device.device_id,
            adb_client=ctx.adb_client,
            ui_adb_client=ctx.ui_adb_client,
            device_width=ctx.device.device_width,
            device_height=ctx.device.device_height,
            poco_client=ctx.poco_client,
        )
        # P2 F7 (version B only): screenrecord stop fix
        controller.p2_tool_fixes = bool(ctx.get_ablation_config().p2_tool_fixes)
        return controller

    elif platform == DevicePlatform.IOS:
        if ctx.ios_client is None:
            raise ValueError("iOS client not initialized for iOS device")

        logger.info(f"Creating iOS controller for device {ctx.device.device_id}")
        return iOSDeviceController(
            ios_client=ctx.ios_client,
            device_id=ctx.device.device_id,
            device_width=ctx.device.device_width,
            device_height=ctx.device.device_height,
        )

    else:
        raise ValueError(f"Unsupported platform: {platform}")


def get_controller(ctx: MobileUseContext) -> MobileDeviceController:
    return create_device_controller(ctx)
