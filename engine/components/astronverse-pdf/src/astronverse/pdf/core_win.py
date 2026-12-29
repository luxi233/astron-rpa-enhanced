import os
from io import BytesIO

import pandas as pd
import pdfplumber
import pypdfium2
from astronverse.actionlib.utils import FileExistenceType, handle_existence
from astronverse.pdf import ImageLayoutType, MergeType, PictureType, SelectRangeType, _handle_files_input
from astronverse.pdf.core import IPDFCore
from astronverse.pdf.error import *
from pdfminer.pdfdocument import PDFPasswordIncorrect
from PIL import Image
from pypdf import PdfReader, PdfWriter


def _ensure_dir(dir_path: str) -> str:
    if dir_path:
        os.makedirs(dir_path, exist_ok=True)
    return dir_path


def _stem(file_path: str) -> str:
    return os.path.splitext(os.path.basename(file_path))[0]


class PDFCore(IPDFCore):
    @staticmethod
    def open_pdf(file_path: str, pwd: str = "") -> PdfReader:
        # 打开PDF文件
        reader = PdfReader(file_path)

        # 检查是否需要解锁
        if reader.is_encrypted:
            # 如果有密码，尝试解锁
            password_type = reader.decrypt(pwd)
            if password_type == 0:
                raise BaseException(PDF_PASSWORD_ERROR_FORMAT.format(pwd), "密码错误")

        return reader

    @staticmethod
    def get_pages_num(file_path: str, pwd: str = "") -> int:
        """
        获取PDF总页数，输出到数字类型变量；支持输入PDF文档加密密码
        """
        reader = PDFCore.open_pdf(file_path, pwd)
        # 获取页面数量
        num_pages = len(reader.pages)
        return num_pages

    @staticmethod
    def get_page_text(
        file_path: str,
        pwd: str = "",
        page_range: str = "",
        select_range: SelectRangeType = SelectRangeType.ALL,
    ) -> list:
        """
        获取PDF文本内容，输出到字符串类型变量；支持输入PDF文档加密密码
        """
        reader = PDFCore.open_pdf(file_path, pwd)
        if page_range and select_range == SelectRangeType.PART:
            page_nums = PDFCore.parse_pages(page_range, len(reader.pages))
        else:
            page_nums = [i for i in range(len(reader.pages))]
        page_text = []
        for page_num in page_nums:
            page = reader.pages[page_num]
            page_text.append(page.extract_text())
        return page_text

    @staticmethod
    def get_images_in_page(
        file_path: str,
        pwd: str = "",
        page_range: str = "",
        save_dir: str = "",
        image_type: PictureType = PictureType.PNG,
        prefix: str = "",
        exist_handle_type: FileExistenceType = FileExistenceType.RENAME,
    ) -> list:
        """
        获取PDF页面图像，输出到图像文件；支持输入PDF文档加密密码
        """
        reader = PDFCore.open_pdf(file_path, pwd)
        image_paths = []
        _ensure_dir(save_dir)
        if page_range:
            page_nums = PDFCore.parse_pages(page_range, len(reader.pages))
        else:
            page_nums = [i for i in range(len(reader.pages))]
        if not prefix:
            prefix = _stem(file_path)
        for page_num in page_nums:
            page = reader.pages[page_num]
            for count, image_file_object in enumerate(page.images):
                image_path = os.path.join(
                    save_dir,
                    f"{prefix}_page{page_num + 1}_{count + 1}.{image_type.value}",
                )
                image_path = handle_existence(image_path, exist_handle_type)
                if image_path:
                    image_paths.append(image_path)
                    with open(image_path, "wb") as fp:
                        fp.write(image_file_object.data)
        return image_paths

    @staticmethod
    def merge_pdf_files(
        merge_type: MergeType = MergeType.FOLDER,
        file_folder_path: str = "",
        files_path: str | list = "",
        save_dir: str = "",
        new_file_name: str = "",
        new_pwd: str = "",
        exist_handle_type: FileExistenceType = FileExistenceType.RENAME,
    ) -> str:
        """
        合并PDF文件，支持合并文件夹中的PDF文件，或者合并指定PDF文件；支持输入PDF文档加密密码
        """
        _ensure_dir(save_dir)
        merger = PdfWriter()
        try:
            # 处理生成的文件名
            if not new_file_name:
                new_file_name = "合并文件.pdf"
            elif not new_file_name.lower().endswith(".pdf"):
                new_file_name += ".pdf"
            new_file_path = os.path.join(save_dir, new_file_name)

            if merge_type == MergeType.FOLDER:
                if not file_folder_path or not os.path.isdir(file_folder_path):
                    raise BaseException(
                        FILE_PATH_ERROR_FORMAT.format(file_folder_path),
                        "PDF文件夹路径有误，请输入正确的路径",
                    )
                pdf_files = sorted(
                    os.path.join(file_folder_path, file)
                    for file in os.listdir(file_folder_path)
                    if file.lower().endswith(".pdf") and os.path.isfile(os.path.join(file_folder_path, file))
                )
                if not pdf_files:
                    raise BaseException(
                        FILE_PATH_ERROR_FORMAT.format(file_folder_path),
                        "指定文件夹中未找到可合并的PDF文件",
                    )
                for pdf_file in pdf_files:
                    merger.append(pdf_file)
            else:
                files_path = _handle_files_input(files_path)
                if not files_path:
                    raise ValueError("待合并的PDF文件列表不能为空")
                for file in files_path:
                    if not os.path.exists(file):
                        raise BaseException(
                            FILE_PATH_ERROR_FORMAT.format(file),
                            "PDF文件路径有误，请输入正确的路径",
                        )
                    merger.append(file)

            if new_pwd:
                merger.encrypt(new_pwd)  # user_password
            new_file_path = handle_existence(new_file_path, exist_handle_type) or ""
            if new_file_path:
                with open(new_file_path, "wb") as out_fp:
                    merger.write(out_fp)
            return new_file_path
        finally:
            merger.close()

    @staticmethod
    def extract_pdf_pages(
        file_path: str,
        pwd: str = "",
        save_dir: str = "",
        page_range: str = "",
        new_file_name: str = "",
        new_pwd: str = "",
        exist_handle_type: FileExistenceType = FileExistenceType.RENAME,
    ) -> str:
        """
        提取PDF页面，支持输入PDF文档加密密码
        """
        _ensure_dir(save_dir)
        reader = PDFCore.open_pdf(file_path, pwd)
        writer = PdfWriter()
        try:
            # 处理生成的文件名
            if not new_file_name:
                new_file_name = _stem(file_path) + "_提取.pdf"
            elif not new_file_name.lower().endswith(".pdf"):
                new_file_name += ".pdf"
            new_file_path = os.path.join(save_dir, new_file_name)

            if page_range:
                page_nums = PDFCore.parse_pages(page_range, len(reader.pages))
            else:
                page_nums = [i for i in range(len(reader.pages))]
            for page_num in page_nums:
                writer.add_page(reader.pages[page_num])
            if new_pwd:
                writer.encrypt(new_pwd)  # user_password
            new_file_path = handle_existence(new_file_path, exist_handle_type) or ""
            if new_file_path:
                with open(new_file_path, "wb") as out_fp:
                    writer.write(out_fp)
            return new_file_path
        finally:
            writer.close()

    @staticmethod
    def extract_forms_from_pdf(
        file_path: str,
        pwd: str = "",
        page_range: str = "",
        combine_flag: bool = True,
        save_dir: str = "",
        new_file_name: str = "",
        exist_handle_type: FileExistenceType = FileExistenceType.RENAME,
    ) -> str:
        """
        提取PDF中的表格，支持输入PDF文档加密密码，转成Excel文件
        """
        _ensure_dir(save_dir)
        tables = []
        # 处理生成的文件名
        if not new_file_name:
            new_file_name = _stem(file_path) + ".xlsx"
        elif not new_file_name.lower().endswith(".xlsx"):
            new_file_name += ".xlsx"
        new_file_path = os.path.join(save_dir, new_file_name)
        try:
            with pdfplumber.open(file_path, password=pwd) as pdf:
                if page_range:
                    page_nums = PDFCore.parse_pages(page_range, len(pdf.pages))
                else:
                    page_nums = [i for i in range(len(pdf.pages))]
                for page_num in page_nums:
                    page = pdf.pages[page_num]
                    raw_tables = page.extract_tables() or []
                    for table in raw_tables:
                        if table and len(table) > 0:
                            tables.append(table)
        except PDFPasswordIncorrect:
            raise BaseException(
                PDF_PASSWORD_ERROR_FORMAT.format(pwd),
                "PDF密码错误，请输入正确的解密密码",
            )

        # 将提取的表格数据转换为pandas DataFrame
        if len(tables) == 0:
            raise Exception("所选页面没有表格")
        dfs = []

        for table in tables:
            header = table[0]
            rows = table[1:] if len(table) > 1 else []
            df = pd.DataFrame(rows, columns=header)
            dfs.append(df)

        new_file_path = handle_existence(new_file_path, exist_handle_type)
        if not new_file_path:
            return ""

        if combine_flag:
            try:
                result_df = pd.concat(dfs, ignore_index=True)
                result_df.to_excel(new_file_path, index=False)
            except pd.errors.InvalidIndexError:
                raise ValueError("无法拼接多表，建议将【是否合并】设置为否")
        else:
            with pd.ExcelWriter(new_file_path) as writer:
                for index in range(1, len(dfs) + 1):
                    dfs[index - 1].to_excel(writer, index=False, sheet_name="Sheet{}".format(str(index)))

        return new_file_path

    @staticmethod
    def pdf_to_image(
        file_path: str,
        pwd: str = "",
        save_dir: str = "",
        page_range: str = "",
        image_type: PictureType = PictureType.PNG,
        prefix: str = "",
        exist_handle_type: FileExistenceType = FileExistenceType.RENAME,
    ) -> list[str]:
        """
        PDF转换为图像，支持输入PDF文档加密密码
        """
        _ensure_dir(save_dir)
        pdf_obj = pypdfium2.PdfDocument(input=file_path, password=pwd)
        output_paths: list[str] = []
        try:
            if page_range:
                page_nums = PDFCore.parse_pages(page_range, len(pdf_obj))
            else:
                page_nums = [i for i in range(len(pdf_obj))]
            if not prefix:
                prefix = _stem(file_path)
            is_jpeg = str(image_type.value).lower() in ("jpg", "jpeg")
            for page_num in page_nums:
                page = pdf_obj[page_num]
                try:
                    bitmap = page.render(
                        scale=int(300 / 72),
                        rotation=0,
                    )
                    pil_image = bitmap.to_pil()
                    try:
                        if is_jpeg and pil_image.mode not in ("RGB", "L"):
                            pil_image = pil_image.convert("RGB")
                        image_path = os.path.join(save_dir, f"{prefix}_{page_num + 1}.{image_type.value}")
                        image_path = handle_existence(image_path, exist_handle_type)
                        if image_path:
                            pil_image.save(image_path, quality=95)
                            output_paths.append(image_path)
                    finally:
                        pil_image.close()
                finally:
                    if hasattr(page, "close"):
                        page.close()
        finally:
            if hasattr(pdf_obj, "close"):
                pdf_obj.close()
        return output_paths

    @staticmethod
    def images_to_pdf(
        image_files: list,
        save_dir: str = "",
        new_file_name: str = "",
        layout_type: ImageLayoutType = ImageLayoutType.SINGLE_PAGE,
        new_pwd: str = "",
        exist_handle_type: FileExistenceType = FileExistenceType.RENAME,
    ) -> str:
        """
        将图片文件转换为PDF，支持多张图片合成一个PDF或每张图片一页
        """
        if not image_files:
            raise ValueError("图片文件列表不能为空")

        _ensure_dir(save_dir)
        valid_image_files = []
        for img_file in image_files:
            if isinstance(img_file, str) and os.path.exists(img_file):
                valid_image_files.append(img_file)
            else:
                raise FileNotFoundError(f"图片文件不存在: {img_file}")

        if not valid_image_files:
            raise ValueError("没有找到有效的图片文件")

        if not new_file_name:
            new_file_name = "转换文件.pdf"
        elif not new_file_name.lower().endswith(".pdf"):
            new_file_name += ".pdf"
        new_file_path = os.path.join(save_dir, new_file_name)

        try:
            if layout_type == ImageLayoutType.SINGLE_PAGE:
                images = []
                total_width = 0
                total_height = 0
                try:
                    for img_file in valid_image_files:
                        with Image.open(img_file) as raw_img:
                            rgb_img = raw_img.convert("RGB") if raw_img.mode != "RGB" else raw_img.copy()
                        images.append(rgb_img)
                        total_width = max(total_width, rgb_img.width)
                        total_height += rgb_img.height

                    merged_image = Image.new("RGB", (total_width, total_height), (255, 255, 255))
                    try:
                        current_height = 0
                        for img in images:
                            merged_image.paste(img, (0, current_height))
                            current_height += img.height

                        new_file_path = handle_existence(new_file_path, exist_handle_type) or ""
                        if new_file_path:
                            if new_pwd:
                                buf = BytesIO()
                                merged_image.save(buf, "PDF")
                                buf.seek(0)
                                reader = PdfReader(buf)
                                writer = PdfWriter()
                                try:
                                    for page in reader.pages:
                                        writer.add_page(page)
                                    writer.encrypt(new_pwd)
                                    with open(new_file_path, "wb") as f:
                                        writer.write(f)
                                finally:
                                    writer.close()
                            else:
                                merged_image.save(new_file_path, "PDF")
                    finally:
                        merged_image.close()
                finally:
                    for img in images:
                        img.close()
            else:
                writer = PdfWriter()
                try:
                    for img_file in valid_image_files:
                        with Image.open(img_file) as raw_img:
                            rgb_img = raw_img.convert("RGB") if raw_img.mode != "RGB" else raw_img.copy()
                        try:
                            temp_pdf = BytesIO()
                            rgb_img.save(temp_pdf, format="PDF")
                            temp_pdf.seek(0)
                            temp_reader = PdfReader(temp_pdf)
                            for page in temp_reader.pages:
                                writer.add_page(page)
                        finally:
                            rgb_img.close()

                    if new_pwd:
                        writer.encrypt(new_pwd)

                    new_file_path = handle_existence(new_file_path, exist_handle_type) or ""
                    if new_file_path:
                        with open(new_file_path, "wb") as f:
                            writer.write(f)
                finally:
                    writer.close()

        except Exception as e:
            raise Exception(f"图片转PDF失败: {str(e)}") from e

        return new_file_path
