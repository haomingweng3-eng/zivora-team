package com.mobileuse.v0

import android.content.ContentProvider
import android.content.ContentValues
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.os.Binder

/**
 * 把 App 名字清单（Apps.launcher）给电脑：adb shell content query --uri content://com.mobileuse.v0.apps
 * 不靠无障碍服务，服务关着也能读（跑真机测试时 V0 服务必须关着：uiautomator 会把它停掉重建，问答 87）。
 * 装了哪些 App 也算隐私：只回给 adb（shell，uid 2000）和 root，手机上别的 App 来读一律拒绝。
 */
class AppsProvider : ContentProvider() {
    override fun onCreate(): Boolean = true

    override fun query(uri: Uri, projection: Array<out String>?, selection: String?, selectionArgs: Array<out String>?,
                       sortOrder: String?): Cursor {
        val uid = Binder.getCallingUid()
        if (uid != SHELL_UID && uid != ROOT_UID) {
            throw SecurityException("只给 adb 读")
        }
        val c = MatrixCursor(arrayOf("label", "package", "activity"))
        for (row in Apps.launcher(requireContext())) {
            c.addRow(row)
        }
        return c
    }

    override fun getType(uri: Uri): String? = null

    override fun insert(uri: Uri, values: ContentValues?): Uri? = null

    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?): Int = 0

    override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<out String>?): Int = 0

    private companion object {
        const val SHELL_UID = 2000
        const val ROOT_UID = 0
    }
}
