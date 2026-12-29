import ftplib
import os
import posixpath


class FtpCore:
    @staticmethod
    def create_ftp(encoding: str = "utf-8", passive: bool = True, timeout: int = 30):
        """
        创建FTP实例（默认启用被动模式与 UTF-8，登录时自动探测服务器是否支持 UTF-8 并回退 GBK）
        """
        ftp_instance = ftplib.FTP(timeout=timeout)
        ftp_instance.encoding = encoding or "utf-8"
        ftp_instance.set_pasv(bool(passive))
        return ftp_instance

    @staticmethod
    def ftp_connection(ftp_instance: ftplib.FTP, host: str, port: int):
        """
        连接FTP
        """
        res = ftp_instance.connect(host, int(port))
        ftp_instance.set_pasv(True)
        return res

    @staticmethod
    def ftp_login(ftp_instance: ftplib.FTP, user: str, password: str):
        """
        登陆ftp，并自动协商 UTF-8 编码（若服务器不支持则回退 GBK）
        """
        res = ftp_instance.login(user, password)
        try:
            ftp_instance.sendcmd("OPTS UTF8 ON")
            ftp_instance.encoding = "utf-8"
        except Exception:
            if getattr(ftp_instance, "encoding", "").lower() == "utf-8":
                ftp_instance.encoding = "gbk"
        return res

    @staticmethod
    def close_ftp(ftp_instance: ftplib.FTP):
        """
        关闭ftp
        """
        return ftp_instance.close()

    @staticmethod
    def get_working_dir(ftp_instance: ftplib.FTP):
        """
        获取当前工作目录
        """
        return ftp_instance.pwd()

    @staticmethod
    def change_working_dir(ftp_instance: ftplib.FTP, working_dir: str):
        """
        切换工作目录
        """
        return ftp_instance.cwd(working_dir)

    @staticmethod
    def get_list(ftp_instance: ftplib.FTP):
        """
        获取当前工作目录下的全部文件及文件夹
        """
        try:
            raw_data = []

            def callback(line):
                raw_data.append(line)

            ftp_instance.retrlines("LIST", callback)
        except ftplib.error_perm as e:
            raise ValueError(f"权限错误或命令不支持：{e}") from e
        except Exception as e:
            raise ValueError(f"发生错误：{e}") from e

        return raw_data

    @staticmethod
    def get_nlst(ftp_instance: ftplib.FTP):
        """
        获取当前工作目录下的全部文件及文件夹
        """
        return ftp_instance.nlst()

    @staticmethod
    def ftp_rename(ftp_instance: ftplib.FTP, old_name: str, new_name: str):
        """
        重命名指定文件/文件夹
        """
        return ftp_instance.rename(old_name, new_name)

    @staticmethod
    def ftp_upload_file(ftp_instance: ftplib.FTP, src_path: str, file_name: str):
        """
        向FTP指定目录上传文件
        """
        bufsize = 65536
        with open(src_path, "rb") as fp:
            ftp_instance.storbinary("STOR " + file_name, fp, bufsize)
        ftp_instance.set_debuglevel(0)
        return FtpCore.get_path(ftp_instance, file_name)

    @staticmethod
    def ftp_upload_dir(ftp_instance: ftplib.FTP, src: str, folder_name: str):
        """
        向FTP指定目录上传文件夹
        """
        if not os.path.isdir(src):
            raise ValueError("{}非有效目录".format(src))

        if not FtpCore.is_dir(ftp_instance, folder_name):
            res = FtpCore.create_dir(ftp_instance, folder_name)
            if not res:
                raise ValueError("工作目录创建失败，请检查FTP连接")

        ftp_instance.cwd(folder_name)

        upload_name_list = os.listdir(src)
        for name in upload_name_list:
            local_path = os.path.join(src, name)
            if os.path.isdir(local_path):
                FtpCore.ftp_upload_dir(ftp_instance, local_path, name)
            else:
                FtpCore.ftp_upload_file(ftp_instance, local_path, name)

        ftp_instance.cwd("..")
        return FtpCore.get_path(ftp_instance, folder_name)

    @staticmethod
    def ftp_delete_file(ftp_instance: ftplib.FTP, file_name: str):
        """
        删除文件
        """
        return ftp_instance.delete(file_name)

    @staticmethod
    def ftp_delete_dir(ftp_instance: ftplib.FTP, dir_name: str):
        """
        删除文件夹（跳过 . 与 .. 防止递归误删上级目录）
        """
        prev_dir = ftp_instance.pwd()
        ftp_instance.cwd(dir_name)
        try:
            name_list = ftp_instance.nlst()
            for raw_name in name_list:
                base = posixpath.basename(str(raw_name).rstrip("/"))
                if not base or base in (".", ".."):
                    continue
                if FtpCore.is_dir(ftp_instance, base):
                    FtpCore.ftp_delete_dir(ftp_instance, base)
                else:
                    FtpCore.ftp_delete_file(ftp_instance, base)
        finally:
            ftp_instance.cwd(prev_dir)
        ftp_instance.rmd(dir_name)

    @staticmethod
    def ftp_download_file(ftp_instance: ftplib.FTP, remote_path, local_path: str):
        bufsize = 65536
        parent_dir = os.path.dirname(os.path.abspath(local_path))
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)
        part_path = f"{local_path}.part"
        try:
            with open(part_path, "wb") as fp:
                ftp_instance.retrbinary(f"RETR {remote_path}", fp.write, bufsize)
            os.replace(part_path, local_path)
        except Exception:
            try:
                if os.path.exists(part_path):
                    os.remove(part_path)
            except OSError:
                pass
            raise
        finally:
            ftp_instance.set_debuglevel(0)
        return local_path

    @staticmethod
    def ftp_download_dir(ftp_instance: ftplib.FTP, remote_path, local_path: str):
        os.makedirs(local_path, exist_ok=True)
        prev_dir = ftp_instance.pwd()
        ftp_instance.cwd(remote_path)
        try:
            name_list = ftp_instance.nlst()
            for raw_name in name_list:
                name = posixpath.basename(str(raw_name).rstrip("/"))
                if not name or name in (".", ".."):
                    continue
                local_item_path = os.path.join(local_path, name)
                if not FtpCore.is_dir(ftp_instance, name):
                    FtpCore.ftp_download_file(ftp_instance, name, local_item_path)
                else:
                    FtpCore.ftp_download_dir(ftp_instance, name, local_item_path)
        finally:
            ftp_instance.cwd(prev_dir)
        return local_path

    @staticmethod
    def get_path(ftp_instance: ftplib.FTP, name: str):
        """
        获取当前工作目录下的文件/文件夹路径（始终使用 POSIX 正斜杠）
        """
        pwd = ftp_instance.pwd()
        return posixpath.join(pwd, name)

    @staticmethod
    def generate_name(ftp_instance, rename: str):
        """
        为重名文件/文件夹生成副本
        """
        base, extension = os.path.splitext(rename)
        counter = 1
        new_name = f"{base}({counter}){extension}"
        while new_name in FtpCore.get_nlst(ftp_instance):
            counter += 1
            new_name = f"{base}({counter}){extension}"
        return new_name

    @staticmethod
    def is_dir(ftp_instance: ftplib.FTP, dir_name: str):
        """
        判断FTP服务器中的指定路径是否存在
        """
        current_dir = ftp_instance.pwd()
        try:
            ftp_instance.cwd(dir_name)
            ftp_instance.cwd(current_dir)
            return True
        except ftplib.error_perm as e:
            return False

    @staticmethod
    def create_dir(ftp_instance: ftplib.FTP, dir_name: str):
        """
        在FTP当前目录下新建文件夹
        """
        try:
            ftp_instance.mkd(dir_name)
            return FtpCore.get_path(ftp_instance, dir_name)
        except ftplib.error_perm as e:
            raise ValueError(e)
